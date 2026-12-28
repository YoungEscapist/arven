//! Read-only catalogue and active profile commands.
use crate::{catalog, lock, read_limited};
use std::io::{self, Write};
use std::path::Path;

const HELP: &str = "\
nit - offline package manager
  nit search [--config DIR] QUERY
  nit show [--config DIR] NAME
  nit list [--config DIR] [--lock FILE]
  nit (search|show) --index FILE --system (x86_64-linux|aarch64-linux) QUERY

The first three commands verify index.tsv with index.pub and index.sig in
/etc/nit for the native platform. list reads /profile/nit.lock by default.
An explicit --index with --system is a structural preview without a signature.
Other commands: lock, closure, missing, install, generations, remove, switch, rollback, gc.";

pub fn run(args: &[String]) -> Result<bool, String> {
    let Some((cmd, rest)) = args.split_first() else {
        return Err(HELP.into());
    };
    if cmd == "--help" && rest.is_empty() {
        writeln!(io::stdout().lock(), "{HELP}").map_err(|e| e.to_string())?;
        #[cfg(feature = "offline-profile")]
        writeln!(io::stdout().lock(), "Offline VM with NIT_OFFLINE_ROOT:\n  nit available\n  nit verify\n  nit plan LOCK\n  nit select LOCK\n  nit install NAME...\n  nit remove NAME\n  nit generations\n  nit switch N\n  nit rollback").map_err(|e| e.to_string())?;
        return Ok(true);
    }
    let native = format!("{}-{}", std::env::consts::ARCH, std::env::consts::OS);
    let mut dir = None;
    let mut file = None;
    let mut params = rest;
    while let [flag, path, tail @ ..] = params {
        let slot = match flag.as_str() {
            "--config" => &mut dir,
            "--lock" if cmd == "list" => &mut file,
            _ => break,
        };
        if path.is_empty() || path.starts_with("--") || slot.replace(Path::new(path)).is_some() {
            return Err(HELP.into());
        }
        params = tail;
    }
    let dir = dir.unwrap_or(Path::new("/etc/nit"));
    if cmd == "list" {
        if !params.is_empty() {
            return Err(HELP.into());
        }
        return installed(dir, file.unwrap_or(Path::new("/profile/nit.lock")), &native);
    }
    if !matches!(cmd.as_str(), "search" | "show") {
        return Err(HELP.into());
    }
    let (query, system, preview) = match params {
        [query] if !query.starts_with("--") => (query, native.as_str(), None),
        [f, file, g, system, query] if rest.len() == 5 && f == "--index" && g == "--system" => {
            (query, system.as_str(), Some(Path::new(file)))
        }
        [f, system, g, file, query] if rest.len() == 5 && f == "--system" && g == "--index" => {
            (query, system.as_str(), Some(Path::new(file)))
        }
        _ => return Err(HELP.into()),
    };
    if !catalog::supported(system)
        || query.is_empty()
        || query.len() > 128
        || query.contains(char::is_control)
    {
        return Err(HELP.into());
    }

    let bytes;
    let catalog = if let Some(file) = preview {
        bytes = read_limited(file, catalog::MAX_BYTES)?;
        catalog::parse(std::str::from_utf8(&bytes).map_err(|_| "non-UTF8 index")?)?
    } else {
        bytes = read_limited(&dir.join("index.tsv"), catalog::MAX_BYTES)?;
        lock::verified_catalog(
            &bytes,
            &lock::read(&dir.join("index.pub"))?,
            &lock::read(&dir.join("index.sig"))?,
        )?
    };
    let mut out = io::stdout().lock();
    let mut found = false;
    for p in catalog.rows.iter().filter(|p| p.system == system) {
        let result = if cmd == "search" && p.attr.contains(query) {
            writeln!(out, "{}\t{}", p.attr, p.version)
        } else if cmd == "show" && p.attr == query {
            writeln!(
                out,
                "name: {}\nversion: {}\nsystem: {}\nnixpkgs: {}\npath: {}",
                p.attr, p.version, p.system, catalog.revision, p.path
            )
        } else {
            continue;
        };
        result.map_err(|e| e.to_string())?;
        found = true;
    }
    Ok(found)
}

fn installed(dir: &Path, file: &Path, system: &str) -> Result<bool, String> {
    let bytes = read_limited(&dir.join("index.tsv"), catalog::MAX_BYTES)?;
    let key = lock::read(&dir.join("index.pub"))?;
    let sig = lock::read(&dir.join("index.sig"))?;
    let profile =
        String::from_utf8(read_limited(file, catalog::MAX_BYTES)?).map_err(|_| "non-UTF8 lock")?;
    // Treat names only as a request. Print nothing before matching every byte
    // of the profile, including platform, revision, count and store paths.
    let mut names = Vec::new();
    for row in profile.lines().skip(1) {
        let (name, _) = row.split_once('\t').ok_or("invalid lock row")?;
        if !catalog::token(name, b"_-") {
            return Err("invalid package name in lock".into());
        }
        names.push(name.to_owned());
    }
    let selected = lock::select(&bytes, &key, &sig, system, &names)?;
    if selected.lock != profile {
        return Err("lock does not match verified selection".into());
    }
    let mut out = io::stdout().lock();
    for row in selected.lock.lines().skip(1) {
        let (package, _) = row.rsplit_once('\t').ok_or("invalid lock row")?;
        writeln!(out, "{package}").map_err(|e| e.to_string())?;
    }
    Ok(true)
}
