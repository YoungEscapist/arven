mod catalog;
mod install;
mod lock;
mod nar;
mod narinfo;
mod profile;
mod sodium;
use std::path::Path;

use std::env;
use std::fs::File;
use std::io::{self, Read, Write};
use std::process::ExitCode;

const USAGE: &str =
    "usage: nit (search|show) --index FILE --system (x86_64-linux|aarch64-linux) NAME";

fn read_limited(file: &Path, max: usize) -> Result<Vec<u8>, String> {
    let mut data = Vec::new();
    File::open(file)
        .and_then(|f| f.take((max + 1) as u64).read_to_end(&mut data))
        .map_err(|e| format!("cannot read {}: {e}", file.display()))?;
    if data.len() > max {
        return Err(format!("{} exceeds {max} bytes", file.display()));
    }
    Ok(data)
}

fn signed(args: &[String]) -> Result<bool, String> {
    let mut fields = std::collections::BTreeMap::new();
    let mut names = &args[1..];
    let cmd = args[0].as_str();
    while let [flag, value, rest @ ..] = names {
        if !flag.starts_with("--") {
            break;
        }
        if value.starts_with("--") || fields.insert(flag.as_str(), value).is_some() {
            return Err(format!("missing or repeated argument {flag}"));
        }
        names = rest;
    }
    if names.is_empty() || names.iter().any(|s| s.starts_with("--")) {
        return Err(format!("nit {cmd}: expected package names after options"));
    }
    let mut take = |name| {
        fields
            .remove(name)
            .ok_or_else(|| format!("nit {cmd}: missing {name}"))
    };
    let index = take("--index")?;
    let key = take("--key")?;
    let sig = take("--signature")?;
    let system = take("--system")?;
    let check = if cmd != "lock" {
        Some((take("--lock")?, take("--metadata")?))
    } else {
        None
    };
    let output = if cmd == "install" {
        Some((take("--root")?, take("--archives")?))
    } else {
        None
    };
    if !fields.is_empty() {
        return Err(format!("nit {cmd}: unsupported options"));
    }
    let bytes = read_limited(Path::new(index), catalog::MAX_BYTES)?;
    let key = lock::read(Path::new(key))?;
    let sig = lock::read(Path::new(sig))?;
    let selected = lock::select(&bytes, &key, &sig, system, names)?;
    if let Some((file, dir)) = check {
        if read_limited(Path::new(file), catalog::MAX_BYTES)? != selected.lock.as_bytes() {
            return Err("lock does not match verified selection".into());
        }
        let all = narinfo::closure(&selected.roots, Path::new(dir))?;
        if let Some((root, cache)) = output {
            install::install(Path::new(root), Path::new(cache), &selected, &all)?;
            println!("installed {} store paths under {root}", all.len());
            return Ok(true);
        }
        let mut out = io::stdout().lock();
        for p in all.values() {
            writeln!(
                out,
                "{}\t{}\t{}\t{}\t{}\t{}",
                p.path,
                p.nar_hash,
                p.nar_size,
                p.compression,
                p.url,
                p.references.len()
            )
            .map_err(|e| e.to_string())?;
        }
        return Ok(true);
    }
    io::stdout()
        .lock()
        .write_all(selected.lock.as_bytes())
        .map_err(|e| e.to_string())?;
    Ok(true)
}

fn run() -> Result<bool, String> {
    let args = env::args_os()
        .skip(1)
        .map(|s| s.into_string().map_err(|_| "expected UTF-8 arguments"))
        .collect::<Result<Vec<_>, _>>()?;
    if args
        .first()
        .is_some_and(|command| matches!(command.as_str(), "lock" | "closure" | "install"))
    {
        return signed(&args);
    }
    if args.first().is_some_and(|command| {
        matches!(
            command.as_str(),
            "remove" | "rollback" | "switch" | "generations" | "gc"
        )
    }) {
        profile::run(&args)?;
        return Ok(true);
    }
    let [cmd, flag1, value1, flag2, value2, query] = &args[..] else {
        return Err(USAGE.into());
    };
    let (file, system) = match (flag1.as_str(), flag2.as_str()) {
        ("--index", "--system") => (value1, value2),
        ("--system", "--index") => (value2, value1),
        _ => return Err(USAGE.into()),
    };
    if !matches!(cmd.as_str(), "search" | "show")
        || !catalog::supported(system)
        || query.is_empty()
        || query.len() > 128
        || query.contains(char::is_control)
    {
        return Err(USAGE.into());
    }

    let bytes = read_limited(Path::new(file), catalog::MAX_BYTES)?;
    let catalog = catalog::parse(std::str::from_utf8(&bytes).map_err(|_| "non-UTF8 index")?)?;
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

fn main() -> ExitCode {
    match run() {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => {
            eprintln!("nit: no matching package on requested platform");
            ExitCode::FAILURE
        }
        Err(e) => {
            eprintln!("nit: {e}");
            ExitCode::from(2)
        }
    }
}
