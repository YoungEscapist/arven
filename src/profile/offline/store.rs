//! Only the offline installer may restore missing paths from archives.
use super::super::{cleanup, directory, store, sync_dir};
use crate::{install, narinfo::VerifiedNarInfo};
use std::fs;
use std::io;
use std::os::unix::fs::DirBuilderExt;
use std::path::Path;

#[cfg(test)]
mod tests;

pub(super) fn ensure<'a>(
    root: &Path,
    items: impl Iterator<Item = &'a VerifiedNarInfo>,
    cache: &Path,
    scratch: &Path,
) -> io::Result<usize> {
    let mut missing = Vec::new();
    store::check(root, items, |info| {
        missing.push(info);
        Ok(())
    })?;
    let store = root.join("nix/store");
    if missing.is_empty() {
        // A retry can reuse objects published before an earlier directory sync failed.
        sync_dir(&store)?;
        return Ok(0);
    }
    directory(cache)?;
    directory(&cache.join("nar"))?;
    let stage = scratch.join(".nit-candidate");
    fs::DirBuilder::new().mode(0o700).create(&stage)?;
    let result = (|| {
        let mut additions = Vec::new();
        for (i, info) in missing.iter().enumerate() {
            let item = install::extract_archive(cache, info, &stage.join(i.to_string()), true)
                .map_err(io::Error::other)?;
            directory(&item)?;
            additions.push((item, install::store_item(root, &info.path)));
        }
        // Only publish after every missing archive and every existing item passed.
        for (item, path) in &additions {
            install::publish(item, path)?;
        }
        sync_dir(&store)?;
        Ok(additions.len())
    })();
    cleanup(
        result,
        fs::remove_dir_all(&stage).and_then(|()| sync_dir(scratch)),
    )
}
