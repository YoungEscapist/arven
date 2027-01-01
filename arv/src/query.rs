//! Read-only catalogue and active profile commands.
use crate::{catalog, lock, read_limited, usage};
use std::io::{self, Write};
use std::path::Path;

const HELP: &str = "\
nit - offline package manager
  nit systems [--config DIR]
  nit search [--config DIR] [--system PLATFORM] QUERY
  nit show [--config DIR] [--system PLATFORM] NAME
  nit list [--config DIR] [--lock FILE [--system PLATFORM]]
  nit verify --root DIR --system PLATFORM --metadata DIR [--config DIR]
  nit (search|show) --index FILE --system (x86_64-linux|aarch64-linux) QUERY
  nit discover [--names FILE] [--system PLATFORM] [--limit N] QUERY
  nit discover [--names FILE] [--system PLATFORM] --exact NAME...
  nit cache-status [--total] --metadata DIR [--metadata DIR ...] --archives DIR STORE_PATH...
  nit cache-status --needed --metadata DIR [--metadata DIR ...] STORE_PATH...
  nit source-plan --help

The first five commands verify index.tsv with index.pub and index.sig in
/etc/nit by default. systems lists each platform and its package count.
search, show and list default to the native platform. list reads /profile/nit.lock
by default. For list, --system requires an explicit --lock FILE.
verify checks the active profile and every installed NAR in its closure.
An explicit --index with --system is a structural preview without a signature.
discover looks up candidate attribute names in a pinned Nixpkgs snapshot.
--exact requires 1 to 128 distinct case-sensitive names, all on the requested platform.
A candidate is not an installable selection. Default file: /etc/nit/nixpkgs.names.
cache-status checks local signed metadata and archive hashes without extracting files.
--total counts shared dependencies once. --needed lists missing metadata names offline.
Other commands: lock, closure, missing, install, generations, remove, switch, rollback, gc.";

pub fn run(args: &[String]) -> Result<bool, String> {
    let Some((cmd, rest)) = args.split_first() else {
        return Err(usage(HELP));
    };
    if cmd == "--help" && rest.is_empty() {
        writeln!(io::stdout().lock(), "{}", usage(HELP)).map_err(|e| e.to_string())?;
        #[cfg(feature = "build-cache")]
        writeln!(io::stdout().lock(), "{}", usage(crate::cache::USAGE))
            .map_err(|e| e.to_string())?;
        #[cfg(feature = "offline-profile")]
        writeln!(io::stdout().lock(), "{}", usage("Offline VM with NIT_OFFLINE_ROOT:\n  nit list   (without options, show this active profile)\n  nit available\n  nit verify\n  nit plan LOCK\n  nit select LOCK\n  nit install NAME...\n  nit remove NAME\n  nit generations\n  nit switch N\n  nit rollback")).map_err(|e| e.to_string())?;
        return Ok(true);
    }
    let native = format!("{}-{}", std::env::consts::ARCH, std::env::consts::OS);
    let lookup = matches!(cmd.as_str(), "search" | "show");
    let mut config = None;
    let mut lock_file = None;
    let mut platform = None;
    let mut index = None;
    let mut root = None;
    let mut metadata = None;
    let mut params = rest;
    while let [flag, value, tail @ ..] = params {
        let slot = match flag.as_str() {
            "--config" => &mut config,
            "--lock" if cmd == "list" => &mut lock_file,
            "--system" if lookup || cmd == "list" || cmd == "verify" => &mut platform,
            "--root" if cmd == "verify" => &mut root,
            "--metadata" if cmd == "verify" => &mut metadata,
            "--index" if lookup => &mut index,
            _ => break,
        };
        if value.is_empty() || value.starts_with("--") || slot.replace(value.as_str()).is_some() {
            return Err(usage(HELP));
        }
        params = tail;
    }
    // A structural preview requires both explicit flags. Never silently
    // downgrade a query that selected a signed configuration directory.
    if index.is_some() && (config.is_some() || platform.is_none()) {
        return Err(usage(HELP));
    }
    let dir = Path::new(config.unwrap_or("/etc/nit"));
    if cmd == "verify" && params.is_empty() {
        let (Some(root), Some(system), Some(metadata)) = (root, platform, metadata) else {
            return Err(usage(HELP));
        };
        if !catalog::supported(system) {
            return Err(usage(HELP));
        }
        crate::profile::verify::run(Path::new(root), system, Path::new(metadata), dir)
            .map_err(|e| format!("verify: {e}"))?;
        return Ok(true);
    }
    let system = platform.unwrap_or(&native);
    if cmd == "list" && params.is_empty() {
        if platform.is_some() && (lock_file.is_none() || !catalog::supported(system)) {
            return Err(usage(HELP));
        }
        return installed(
            dir,
            Path::new(lock_file.unwrap_or("/profile/nit.lock")),
            system,
        );
    }
    let query = match params {
        [] if cmd == "systems" => None,
        [query]
            if lookup
                && catalog::supported(system)
                && !query.is_empty()
                && !query.starts_with("--")
                && query.len() <= 128
                && !query.contains(char::is_control) =>
        {
            Some(query.as_str())
        }
        _ => return Err(usage(HELP)),
    };

    let bytes;
    let catalog = if let Some(file) = index {
        bytes = read_limited(Path::new(file), catalog::MAX_BYTES)?;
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
    let Some(query) = query else {
        // The verified catalogue is strictly ordered by (system, attribute).
        for group in catalog.rows.chunk_by(|a, b| a.system == b.system) {
            writeln!(out, "{}\t{}", group[0].system, group.len()).map_err(|e| e.to_string())?;
        }
        return Ok(true);
    };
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
    print_packages(&selected.lock).map_err(|e| e.to_string())?;
    Ok(true)
}

/// Both callers have matched the entire selection against the signed index.
pub(crate) fn print_packages(verified_lock: &str) -> io::Result<()> {
    let mut out = io::stdout().lock();
    for row in verified_lock.lines().skip(1) {
        let (package, _) = row
            .rsplit_once('\t')
            .ok_or_else(|| io::Error::other("invalid lock row"))?;
        writeln!(out, "{package}")?;
    }
    Ok(())
}
