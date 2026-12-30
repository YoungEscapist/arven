//! Compare private source image state with independently verified recipe data.
use super::scratch::Scratch;
use super::{
    active, generations, invalid, kind, lock_image, manage, origin, publish_profile, read, Image,
    MAX_IMAGE_INFO,
};
use crate::{catalog, install};
use std::collections::BTreeSet;
use std::fs;
use std::io::{self, Write};
use std::path::Path;

pub(crate) const FULL: &str = "nit-source-image-v1";
pub(crate) const EMPTY: &str = "nit-source-image-empty-v1";

pub(crate) fn verified_operation<'a>(
    root: &Path,
    lock: &str,
    expected: impl Iterator<Item = (&'a str, &'a BTreeSet<&'a str>)>,
    mut object: impl FnMut(&str, &Path) -> io::Result<()>,
    operation: &[String],
) -> io::Result<()> {
    let _guard = lock_image(root)?;
    let marker = read(&root.join(".nit-image"), MAX_IMAGE_INFO)?;
    if !matches!(
        marker.split_once('\t').map(|(version, _)| version),
        Some(FULL | EMPTY)
    ) {
        return Err(invalid("expected a source image"));
    }
    let initial = origin(root, &marker)?;
    if initial != lock {
        return Err(invalid(
            "origin lock does not match signed source selection",
        ));
    }
    let mut image = Image::parse(root, &initial, &marker)?;
    let mut count = 0;
    for (path, references) in expected {
        let (ty, refs) = image
            .graph
            .get(path)
            .ok_or(invalid("missing source image graph node"))?;
        if !references.iter().copied().eq(refs.iter().copied()) || kind(root, path)? != *ty {
            return Err(invalid(
                "image graph does not match signed source runtime closure",
            ));
        }
        count += 1;
    }
    if image.graph.len() != count {
        return Err(invalid("image graph has unexpected source runtime nodes"));
    }
    // A verified directory entry for every path plus the exact entry count
    // excludes undeclared objects, including objects outside the active profile.
    let store =
        fs::read_dir(root.join("nix/store"))?.try_fold(0, |n, entry| entry.map(|_| n + 1))?;
    if store != count {
        return Err(invalid("unexpected objects in source image store"));
    }
    for &path in image.graph.keys() {
        object(path, &install::store_item(root, path))?;
    }

    let ids = generations(root)?;
    let current = active(root)?;
    if !ids.contains(&1) || !ids.contains(&current) {
        return Err(invalid("missing active or initial generation"));
    }
    for &id in &ids {
        let (parent, _) = image.load(id)?;
        if parent != 0 && !ids.contains(&parent) {
            return Err(invalid("missing parent generation"));
        }
        let dir = root.join(format!("profiles/{id}"));
        if fs::read_dir(dir)?.try_fold(0, |n, entry| entry.map(|_| n + 1))? != 4 {
            return Err(invalid("unexpected files in source image generation"));
        }
    }
    let scratch = operation
        .first()
        .is_some_and(|command| matches!(command.as_str(), "select" | "switch"))
        .then(|| Scratch::new(root))
        .transpose()?;
    if let Some(scratch) = &scratch {
        image.staging = &scratch.0;
    }
    operate(&image, &ids, current, store, operation)
}

fn operate(
    image: &Image<'_>,
    ids: &BTreeSet<u64>,
    current: u64,
    store_paths: usize,
    operation: &[String],
) -> io::Result<()> {
    let mut out = io::stdout().lock();
    let (command, args) = operation
        .split_first()
        .map_or(("verify", &[][..]), |(command, args)| {
            (command.as_str(), args)
        });
    match (command, args) {
        ("verify", []) => {
            writeln!(
                out,
                "generation {current} verified, {store_paths} store paths"
            )
        }
        ("switch", [_]) => {
            manage(image, ids, current, command, args)?;
            writeln!(out, "generation {} active", active(image.root)?)
        }
        ("plan" | "select", [path]) => {
            let input = read(Path::new(path), catalog::MAX_BYTES)?;
            let empty = image.select(std::iter::empty())?;
            let wanted = if input == empty.lock {
                empty
            } else {
                let full = image.select(image.packages.keys().copied())?;
                if input != full.lock {
                    return Err(invalid(
                        "lock must match the full signed source selection or its empty lock",
                    ));
                }
                full
            };
            let (_, installed) = image.load(current)?;
            if command == "plan" {
                for name in installed
                    .packages
                    .keys()
                    .filter(|name| !wanted.packages.contains_key(*name))
                {
                    writeln!(out, "- {name}")?;
                }
                for name in wanted
                    .packages
                    .keys()
                    .filter(|name| !installed.packages.contains_key(*name))
                {
                    writeln!(out, "+ {name}")?;
                }
                return Ok(());
            }
            if wanted.lock == installed.lock {
                return writeln!(out, "generation {current} unchanged");
            }
            publish_profile(image, ids, current, &wanted)?;
            writeln!(
                out,
                "generation {} active, 0 new store paths",
                active(image.root)?
            )
        }
        _ => Err(invalid(
            "expected source profile plan, select, switch or verify",
        )),
    }
}
