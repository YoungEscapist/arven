mod archive;
#[cfg(feature = "build-cache")]
mod cache;
mod cache_status;
mod catalog;
mod decode;
mod discover;
mod install;
mod lock;
mod nar;
mod nar_dump;
mod narinfo;
mod profile;
mod query;
mod sodium;
mod source_plan;
use std::path::Path;

use std::env;
use std::fs::File;
use std::io::{self, Read, Write};
use std::process::ExitCode;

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
        return Err(format!(
            "{} {cmd}: expected package names after options",
            program()
        ));
    }
    let mut take = |name| {
        fields
            .remove(name)
            .ok_or_else(|| format!("{} {cmd}: missing {name}", program()))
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
        return Err(format!("{} {cmd}: unsupported options", program()));
    }
    let bytes = read_limited(Path::new(index), catalog::MAX_BYTES)?;
    let key = lock::read(Path::new(key))?;
    let sig = lock::read(Path::new(sig))?;
    let selected = lock::select(&bytes, &key, &sig, system, names)?;
    if let Some((file, dir)) = check {
        if read_limited(Path::new(file), catalog::MAX_BYTES)? != selected.lock.as_bytes() {
            return Err("lock does not match verified selection".into());
        }
        if cmd == "missing" {
            let names = narinfo::missing(&selected.roots, Path::new(dir))?;
            let mut out = io::stdout().lock();
            for name in names {
                writeln!(out, "{name}").map_err(|e| e.to_string())?;
            }
            return Ok(true);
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

fn program() -> &'static str {
    if env::args_os()
        .next()
        .is_some_and(|arg| Path::new(&arg).file_name() == Some(std::ffi::OsStr::new("arv")))
    {
        "arv"
    } else {
        "nit"
    }
}

// Only render whole command names in help templates. Paths such as
// /etc/nit and /profile/nit.lock are shared by the two entry points.
fn usage(template: &str) -> String {
    if program() == "nit" {
        return template.to_owned();
    }
    template
        .split_inclusive(char::is_whitespace)
        .map(|word| if word == "nit " { "arv " } else { word })
        .collect()
}

fn run() -> Result<bool, String> {
    let args = env::args_os()
        .skip(1)
        .map(|s| s.into_string().map_err(|_| "expected UTF-8 arguments"))
        .collect::<Result<Vec<_>, _>>()?;
    if args == ["--version"] {
        println!("{} {}", program(), include_str!("../../VERSION").trim());
        return Ok(true);
    }
    if let [first, rest @ ..] = args.as_slice() {
        if first == "discover" {
            return discover::run(rest);
        }
        if first == "cache-status" {
            return cache_status::run(rest);
        }
    }
    let found = dispatch(&args)?;
    if !found {
        eprintln!("{}: no matching package on requested platform", program());
    }
    Ok(found)
}

fn dispatch(args: &[String]) -> Result<bool, String> {
    if let [first, rest @ ..] = args {
        if first == "source-plan" {
            source_plan::run(rest)?;
            return Ok(true);
        }

        #[cfg(feature = "source-image")]
        if matches!(
            first.as_str(),
            "source-image" | "source-verify" | "source-profile"
        ) {
            source_plan::image::run(first, rest)?;
            return Ok(true);
        }
    }
    #[cfg(feature = "build-cache")]
    if let [first, rest @ ..] = args {
        if first == "cache" {
            cache::run(rest)?;
            return Ok(true);
        }
    }
    #[cfg(feature = "offline-profile")]
    if let Some(result) = profile::offline::dispatch(args) {
        result?;
        return Ok(true);
    }
    if args.first().is_some_and(|command| {
        matches!(command.as_str(), "lock" | "closure" | "missing" | "install")
    }) {
        return signed(args);
    }
    if args.first().is_some_and(|command| {
        matches!(
            command.as_str(),
            "remove" | "rollback" | "switch" | "generations" | "gc"
        )
    }) {
        profile::run(args)?;
        return Ok(true);
    }
    query::run(args)
}

fn main() -> ExitCode {
    match run() {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::FAILURE,
        Err(e) => {
            let message = if e.starts_with("usage: nit ") || e.starts_with("  nit cache ") {
                usage(&e)
            } else {
                e
            };
            eprintln!("{}: {message}", program());
            ExitCode::from(2)
        }
    }
}
