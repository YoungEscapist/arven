//! Only the offline installer may restore missing paths from archives.
use super::super::{directory, store};
use crate::{install, nar, narinfo::VerifiedNarInfo};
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
    if missing.is_empty() {
        return Ok(0);
    }
    directory(cache)?;
    directory(&cache.join("nar"))?;
    let stage = scratch.join(".nit-candidate");
    fs::DirBuilder::new().mode(0o700).create(&stage)?;
    let result = (|| {
        let mut additions = Vec::new();
        for (i, info) in missing.iter().enumerate() {
            let data = install::checked_archive(cache, info).map_err(io::Error::other)?;
            let item = nar::extract(data.as_slice(), &stage.join(i.to_string()), info.nar_size)?;
            directory(&item)?;
            additions.push((item, install::store_item(root, &info.path)));
        }
        // Only publish after every missing archive and every existing item passed.
        for (item, path) in &additions {
            install::publish(item, path)?;
        }
        Ok(additions.len())
    })();
    fs::remove_dir_all(&stage)?;
    result
}
