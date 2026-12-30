//! Compare private source image state with independently verified recipe data.
use super::{active, generations, invalid, kind, lock_image, origin, read, Image, MAX_IMAGE_INFO};
use crate::install;
use std::collections::BTreeSet;
use std::fs;
use std::io;
use std::path::Path;

pub(crate) const FULL: &str = "nit-source-image-v1";
pub(crate) const EMPTY: &str = "nit-source-image-empty-v1";

pub(crate) fn with_verified<'a, T>(
    root: &Path,
    lock: &str,
    expected: impl Iterator<Item = (&'a str, &'a BTreeSet<&'a str>)>,
    mut object: impl FnMut(&str, &Path) -> io::Result<()>,
    operation: impl FnOnce(&Image<'_>, &BTreeSet<u64>, u64) -> io::Result<T>,
) -> io::Result<T> {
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
    let image = Image::parse(root, &initial, &marker)?;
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
    operation(&image, &ids, current)
}
