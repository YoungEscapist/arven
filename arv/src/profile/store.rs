//! Read-only verification of installed paths against signed NARs.
//! Encode symlink targets as bytes, never resolve them against the host.
use super::{directory, invalid, Selection};
use crate::{install, nar_dump, narinfo::VerifiedNarInfo, sodium};
use std::collections::BTreeMap;
use std::io;
use std::path::Path;

#[cfg(test)]
mod tests;

fn nar_hash(path: &Path, size: u64) -> io::Result<String> {
    if size > install::MAX_OBJECT as u64 {
        return Err(invalid("unsupported signed NAR size"));
    }
    let mut hash = sodium::Sha256::new().map_err(io::Error::other)?;
    nar_dump::serialize(path, size, |bytes| {
        hash.update(bytes).map_err(io::Error::other)
    })?;
    hash.finish().map_err(io::Error::other)
}

fn verify(path: &Path, info: &VerifiedNarInfo) -> io::Result<()> {
    directory(path)?;
    verify_nar(path, info)
}

pub(super) fn verify_nar(path: &Path, info: &VerifiedNarInfo) -> io::Result<()> {
    if nar_hash(path, info.nar_size)? != info.nar_hash {
        return Err(invalid("store item hash mismatch"));
    }
    Ok(())
}

pub(super) fn check<'a>(
    root: &Path,
    items: impl Iterator<Item = &'a VerifiedNarInfo>,
    mut missing: impl FnMut(&'a VerifiedNarInfo) -> io::Result<()>,
) -> io::Result<()> {
    let mut total = 0;
    for info in items {
        if info.nar_size > install::MAX_OBJECT as u64 || total + info.nar_size > install::MAX_IMAGE
        {
            return Err(invalid("offline selection exceeds image budget"));
        }
        total += info.nar_size;
        let path = install::store_item(root, &info.path);
        match path.symlink_metadata() {
            Err(e) if e.kind() == io::ErrorKind::NotFound => missing(info)?,
            Err(e) => return Err(e),
            Ok(_) => verify(&path, info).map_err(|e| {
                io::Error::other(format!(
                    "existing store path differs from signed archive: {}: {e}",
                    info.path
                ))
            })?,
        }
    }
    Ok(())
}

pub(super) fn verify_profile(
    root: &Path,
    profile: &Selection<'_>,
    all: &BTreeMap<String, VerifiedNarInfo>,
) -> io::Result<()> {
    let paths = profile
        .paths
        .lines()
        .map(|name| all.get(name).ok_or(invalid("missing verified store path")))
        .collect::<io::Result<Vec<_>>>()?;
    check(root, paths.into_iter(), |info| {
        Err(io::Error::other(format!(
            "missing store path: {}",
            info.path
        )))
    })
}
