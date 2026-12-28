mod catalog;
mod lock;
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
    let usage = "usage: nit lock --index FILE --key FILE --signature FILE --system SYSTEM NAME...";
    let [index_flag, index, key_flag, key, sig_flag, sig, sys_flag, system, names @ ..] = args
    else {
        return Err(usage.into());
    };
    if index_flag != "--index"
        || key_flag != "--key"
        || sig_flag != "--signature"
        || sys_flag != "--system"
    {
        return Err(usage.into());
    }
    let bytes = read_limited(Path::new(index), catalog::MAX_BYTES)?;
    let key = lock::read(Path::new(key))?;
    let sig = lock::read(Path::new(sig))?;
    let selected = lock::select(&bytes, &key, &sig, system, names)?;
    debug_assert_eq!(selected.roots.len(), names.len());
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
    if args.first().is_some_and(|command| command == "lock") {
        return signed(&args[1..]);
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
