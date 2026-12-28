//! Opt-in package operations on a private image root. Installed programs are
//! never executed here. Their absolute store links are for the guest only.
mod store;

use super::{
    active, directory, generations, hash, invalid, lock_root, manage, origin, publish_profile,
    read, Image, MAX_IMAGE_INFO,
};
use crate::{catalog, lock, narinfo, read_limited};
use std::collections::BTreeSet;
use std::io::{self, Write};
use std::path::Path;

pub(crate) fn dispatch(args: &[String]) -> Option<Result<(), String>> {
    let (cmd, rest) = args.split_first()?;
    let root = std::env::var_os("NIT_OFFLINE_ROOT")?;
    if !matches!(
        cmd.as_str(),
        "install" | "remove" | "rollback" | "switch" | "generations" | "available" | "verify"
    ) || rest.iter().any(|arg| arg.starts_with("--"))
    {
        return None;
    }
    Some(run(Path::new(&root), cmd, rest).map_err(|e| format!("{cmd}: {e}")))
}

fn names(lock: &str) -> io::Result<Vec<String>> {
    lock.lines()
        .skip(1)
        .map(|row| {
            row.split_once('\t')
                .map(|(name, _)| name.to_owned())
                .ok_or(invalid("invalid offline package lock"))
        })
        .collect()
}

fn run(root: &Path, cmd: &str, args: &[String]) -> io::Result<()> {
    if !root.is_absolute() {
        return Err(invalid(
            "NIT_OFFLINE_ROOT must be an absolute private directory",
        ));
    }
    let _guard = lock_root(root)?;
    let ids = generations(root)?;
    let current = active(root)?;
    if !ids.contains(&current) || !ids.contains(&1) {
        return Err(invalid("missing active or initial profile"));
    }
    let initial_marker = read(&root.join(".nit-image"), MAX_IMAGE_INFO)?;
    let initial = origin(root, &initial_marker)?;
    Image::parse(root, &initial, &initial_marker)?.load(1)?;

    let media = root.join(".nit-offline");
    directory(&media)?;
    let index =
        read_limited(&media.join("index.tsv"), catalog::MAX_BYTES).map_err(io::Error::other)?;
    let key = lock::read(&media.join("index.pub")).map_err(io::Error::other)?;
    let sig = lock::read(&media.join("index.sig")).map_err(io::Error::other)?;
    let system = format!("{}-{}", std::env::consts::ARCH, std::env::consts::OS);
    let select = |names: &[String]| {
        lock::select(&index, &key, &sig, &system, names).map_err(io::Error::other)
    };
    let available = read(&media.join("available.lock"), catalog::MAX_BYTES)?;
    let full = select(&names(&available)?)?;
    if full.lock != available || select(&names(&initial)?)?.lock != initial {
        return Err(invalid("offline lock does not match signed index"));
    }

    // Reconstruct the superset without installing optional store paths. This
    // mode supports the directory outputs of the pinned VM catalogue.
    let metadata = media.join("metadata");
    directory(&metadata)?;
    let all = narinfo::closure(&full.roots, &metadata).map_err(io::Error::other)?;
    let mut graph = String::new();
    for info in all.values() {
        graph.push_str(&info.path);
        graph.push_str("\tdir");
        for reference in &info.references {
            graph.push('\t');
            graph.push_str(reference);
        }
        graph.push('\n');
    }
    let marker = format!(
        "nit-image-v2\t{}\t{}\n{graph}",
        hash(&available)?,
        hash(&graph)?
    );
    let mut image = Image::parse(root, &available, &marker)?;
    image.minimum = Some(&initial);
    image.load(1)?;
    let (parent, installed) = image.load(current)?;
    let verify = |profile: &super::Selection<'_>| -> io::Result<()> {
        let paths = profile
            .paths
            .lines()
            .map(|name| all.get(name).ok_or(invalid("missing verified store path")))
            .collect::<io::Result<Vec<_>>>()?;
        store::check(root, paths.into_iter(), None)?;
        Ok(())
    };
    match cmd {
        "verify" if args.is_empty() => {
            verify(&installed)?;
            println!(
                "generation {current} verified, {} store paths",
                installed.paths.lines().count()
            );
            Ok(())
        }
        "available" if args.is_empty() => {
            let mut out = io::stdout().lock();
            for name in image.packages.keys() {
                let state = if installed.packages.contains_key(name) {
                    "installed"
                } else {
                    "available"
                };
                writeln!(out, "{name}\t{state}")?;
            }
            Ok(())
        }
        "install" if !args.is_empty() => {
            let mut wanted = installed.packages.keys().copied().collect::<BTreeSet<_>>();
            for name in args {
                if !image.packages.contains_key(name.as_str()) {
                    return Err(invalid(
                        "package is not on the offline medium, try nit available",
                    ));
                }
                wanted.insert(name.as_str());
            }
            if wanted.len() == installed.packages.len() {
                verify(&installed)?;
                println!("generation {current} unchanged");
                return Ok(());
            }
            let names = wanted
                .iter()
                .map(|name| name.to_string())
                .collect::<Vec<_>>();
            let chosen = select(&names)?;
            let closure = narinfo::closure(&chosen.roots, &metadata).map_err(io::Error::other)?;
            let archives = media.join("archives");
            let added = store::check(root, closure.values(), Some(&archives))?;
            let selected = image.select(wanted.into_iter())?;
            if selected.lock != chosen.lock {
                return Err(invalid("offline selection mismatch"));
            }
            publish_profile(&image, &ids, current, &selected)?;
            println!(
                "generation {} active, {added} new store paths",
                active(root)?
            );
            Ok(())
        }
        "remove" | "rollback" | "switch" | "generations" => {
            let target = match (cmd, args) {
                ("rollback", []) => Some(parent),
                ("switch", [n]) => Some(super::number(n)?),
                _ => None,
            };
            if let Some(number) = target {
                if !ids.contains(&number) {
                    return Err(invalid("no such generation"));
                }
                verify(&image.load(number)?.1)?;
            } else if let ("remove", [name]) = (cmd, args) {
                verify(&image.select(installed.packages.keys().copied().filter(|&s| s != name))?)?;
            }
            manage(&image, &ids, current, cmd, args)?;
            if cmd != "generations" {
                println!("generation {} active", active(root)?);
            }
            Ok(())
        }
        _ => Err(invalid("expected nit install NAME... or nit available")),
    }
}
