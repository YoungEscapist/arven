//! Compare private source image state with independently verified recipe data.
use super::scratch::Scratch;
use super::{
    active, generations, invalid, kind, lock_image, manage, origin, publish_profile, read, Image,
    MAX_IMAGE_INFO,
};
use crate::{catalog, install, narinfo::VerifiedNarInfo};
use std::collections::BTreeSet;
use std::fs;
use std::io::{self, Write};
use std::path::Path;

pub(crate) const FULL: &str = "nit-source-image-v1";
pub(crate) const EMPTY: &str = "nit-source-image-empty-v1";
pub(crate) const MIXED: &str = "nit-source-image-mixed-v1";
pub(crate) const MIXED_EMPTY: &str = "nit-source-image-mixed-empty-v1";

pub(crate) fn verify_binary(path: &Path, info: &VerifiedNarInfo) -> io::Result<()> {
    super::store::verify_nar(path, info).map_err(|e| {
        io::Error::other(format!(
            "binary store path differs from signed NAR: {}: {e}",
            info.path
        ))
    })
}

// The origin lock of an empty variant image is an inventory. It must
// never become a generation containing both alternatives.
fn check_variants(selection: &super::Selection<'_>, variants: Option<[&str; 2]>) -> io::Result<()> {
    if variants.is_some_and(|names| names.iter().all(|n| selection.packages.contains_key(n))) {
        return Err(invalid("source variants are mutually exclusive"));
    }
    Ok(())
}

pub(crate) fn verified_operation<'a, R: IntoIterator<Item = &'a str>>(
    root: &Path,
    lock: &str,
    versions: [&str; 2],
    expected: impl Iterator<Item = (&'a str, R)>,
    mut object: impl FnMut(&str, &Path) -> io::Result<()>,
    operation: &[String],
    variants: Option<[&str; 2]>,
) -> io::Result<()> {
    let _guard = lock_image(root)?;
    let marker = read(&root.join(".nit-image"), MAX_IMAGE_INFO)?;
    if !marker
        .split_once('\t')
        .is_some_and(|(version, _)| versions.contains(&version))
    {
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
        if !references.into_iter().eq(refs.iter().copied()) || kind(root, path)? != *ty {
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
        let (parent, generation) = image.load(id)?;
        check_variants(&generation, variants)?;
        if parent != 0 && !ids.contains(&parent) {
            return Err(invalid("missing parent generation"));
        }
        let dir = root.join(format!("profiles/{id}"));
        if fs::read_dir(dir)?.try_fold(0, |n, entry| entry.map(|_| n + 1))? != 4 {
            return Err(invalid("unexpected files in source image generation"));
        }
    }
    operate(&image, &ids, current, store, operation, variants)
}

fn operate(
    image: &Image<'_>,
    ids: &BTreeSet<u64>,
    current: u64,
    store_paths: usize,
    operation: &[String],
    variants: Option<[&str; 2]>,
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
            Scratch::run(image.root, |stage| {
                manage(image, stage, ids, current, command, args)
            })?;
            writeln!(out, "generation {} active", active(image.root)?)
        }
        ("plan" | "select", [path]) => {
            let input = read(Path::new(path), catalog::MAX_BYTES)?;
            let wanted = canonical_subset(image, &input)?;
            check_variants(&wanted, variants)?;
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
            Scratch::run(image.root, |stage| {
                publish_profile(image, stage, ids, current, &wanted)
            })?;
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

fn canonical_subset<'a>(image: &Image<'a>, input: &str) -> io::Result<super::Selection<'a>> {
    let names = input
        .lines()
        .skip(1)
        .map(|row| row.split('\t').next().unwrap());
    let mismatch = if image.packages.len() == 1 {
        "lock must match the full signed source selection or its empty lock"
    } else {
        "lock must match a canonical subset of the signed selection"
    };
    let wanted = image.select(names).map_err(|_| invalid(mismatch))?;
    if input != wanted.lock {
        return Err(invalid(mismatch));
    }
    Ok(wanted)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{lock, profile::tests::Temp};

    #[test]
    fn accepts_the_four_canonical_subsets_of_a_mixed_lock() {
        let temp = Temp::new();
        let signed = |names: &[&str]| {
            lock::select(
                include_bytes!("../../catalog/small.tsv"),
                include_bytes!("../../tests/fixtures/demo.pub"),
                include_bytes!("../../tests/fixtures/demo.sig"),
                "x86_64-linux",
                &names
                    .iter()
                    .map(|name| name.to_string())
                    .collect::<Vec<_>>(),
            )
            .unwrap()
        };
        let full = signed(&["fd", "ripgrep"]);
        for path in &full.roots {
            fs::create_dir_all(install::store_item(&temp.0, path)).unwrap();
        }
        super::super::initialize_graph(
            &temp.0,
            &full.lock,
            MIXED_EMPTY,
            full.roots.iter().map(|&path| (path, std::iter::empty())),
        )
        .unwrap();
        let marker = read(&temp.0.join(".nit-image"), MAX_IMAGE_INFO).unwrap();
        let image = Image::parse(&temp.0, &full.lock, &marker).unwrap();
        assert!(image.load(1).unwrap().1.packages.is_empty());
        assert!(super::super::execute(&temp.0, "switch", &["1".into()])
            .unwrap_err()
            .to_string()
            .contains("requires source-profile"));
        for names in [&[][..], &["fd"], &["ripgrep"], &["fd", "ripgrep"]] {
            let lock = signed(names).lock;
            let subset = canonical_subset(&image, &lock).unwrap();
            assert!(subset.packages.keys().copied().eq(names.iter().copied()));
            assert!(check_variants(&subset, None).is_ok());
            assert_eq!(
                check_variants(&subset, Some(["fd", "ripgrep"])).is_ok(),
                names.len() < 2
            );
        }
        let mut rows = full.lock.lines();
        let [header, first, second] = [
            rows.next().unwrap(),
            rows.next().unwrap(),
            rows.next().unwrap(),
        ];
        for bad in [
            format!("{header}\n{second}\n{first}\n"),
            format!("{header}\n{first}\n{first}\n"),
            full.lock.replace("fd\t", "other\t"),
            full.lock.replace("x86_64-linux", "aarch64-linux"),
            full.lock.replace("/nix/store/", "/nix/store/0"),
            full.lock.trim_end().into(),
        ] {
            assert!(canonical_subset(&image, &bad).is_err(), "{bad:?}");
        }
    }
}
