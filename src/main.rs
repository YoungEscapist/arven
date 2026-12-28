mod catalog;

use std::env;
use std::fs::File;
use std::io::{self, Read, Write};
use std::process::ExitCode;

const USAGE: &str =
    "usage: nit (search|show) --index FILE --system (x86_64-linux|aarch64-linux) NAME";

fn run() -> Result<bool, String> {
    let args = env::args_os()
        .skip(1)
        .map(|s| s.into_string().map_err(|_| "expected UTF-8 arguments"))
        .collect::<Result<Vec<_>, _>>()?;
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

    let mut data = String::new();
    File::open(file)
        .and_then(|f| {
            f.take((catalog::MAX_BYTES + 1) as u64)
                .read_to_string(&mut data)
        })
        .map_err(|e| format!("cannot read index: {e}"))?;
    let catalog = catalog::parse(&data)?;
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
