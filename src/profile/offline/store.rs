//! Verify an existing store directory by re-encoding its signed NAR. For a
//! missing path use only the authenticated archive. Never follow store links.
use super::super::{directory, invalid};
use crate::{install, nar, narinfo::VerifiedNarInfo, sodium};
use std::fs::{self, File};
use std::io::{self, Read};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
use std::path::Path;

#[cfg(test)]
mod tests;

struct Dump {
    data: Vec<u8>,
    limit: usize,
    left: usize,
}

impl Dump {
    fn slot(&mut self, len: u64) -> io::Result<&mut [u8]> {
        // Every NAR field starts with a little endian length, then zero padding
        // rounds the next start position to a multiple of eight bytes.
        if len > self.limit as u64 {
            return Err(invalid("store item exceeds signed NarSize"));
        }
        let start = self.data.len() + 8;
        let end = start + len as usize;
        let padded = end.next_multiple_of(8);
        if padded > self.limit {
            return Err(invalid("store item exceeds signed NarSize"));
        }
        self.data.extend_from_slice(&len.to_le_bytes());
        self.data.resize(padded, 0);
        Ok(&mut self.data[start..end])
    }

    fn fields(&mut self, tokens: &[&[u8]]) -> io::Result<()> {
        for value in tokens {
            self.slot(value.len() as u64)?.copy_from_slice(value);
        }
        Ok(())
    }

    fn node(&mut self, path: &Path, depth: usize) -> io::Result<()> {
        if self.left == 0 || depth > 128 {
            return Err(invalid("store tree exceeds NAR limits"));
        }
        self.left -= 1;
        let m = path.symlink_metadata()?;
        self.fields(&[b"(", b"type"])?;
        if m.is_symlink() {
            self.fields(&[
                b"symlink",
                b"target",
                fs::read_link(path)?.as_os_str().as_bytes(),
            ])?;
        } else if m.is_dir() {
            self.fields(&[b"directory"])?;
            let mut names = Vec::new();
            for entry in fs::read_dir(path)? {
                if names.len() >= self.left {
                    return Err(invalid("too many store entries"));
                }
                names.push(entry?.file_name());
            }
            names.sort_unstable_by(|a, b| a.as_bytes().cmp(b.as_bytes()));
            for name in names {
                self.fields(&[b"entry", b"(", b"name", name.as_bytes(), b"node"])?;
                self.node(&path.join(name), depth + 1)?;
                self.fields(&[b")"])?;
            }
        } else if m.is_file() {
            self.fields(&[b"regular"])?;
            if m.permissions().mode() & 0o100 != 0 {
                self.fields(&[b"executable", b""])?;
            }
            self.fields(&[b"contents"])?;
            let mut f = File::open(path)?;
            f.read_exact(self.slot(m.len())?)?;
            if f.read(&mut [0])? != 0 {
                return Err(invalid("store file grew during verification"));
            }
        } else {
            return Err(invalid("unsupported store object type"));
        }
        self.fields(&[b")"])
    }
}

fn encode(path: &Path, size: u64) -> io::Result<Vec<u8>> {
    if size > install::MAX_OBJECT as u64 || size % 8 != 0 {
        return Err(invalid("unsupported signed NAR size"));
    }
    let limit = size as usize;
    let mut dump = Dump {
        data: Vec::with_capacity(limit),
        limit,
        left: 100_000,
    };
    dump.fields(&[b"nix-archive-1"])?;
    dump.node(path, 0)?;
    if dump.data.len() != limit {
        return Err(invalid("store item shorter than signed NarSize"));
    }
    Ok(dump.data)
}

fn verify(path: &Path, info: &VerifiedNarInfo) -> io::Result<()> {
    directory(path)?;
    let data = encode(path, info.nar_size)?;
    if sodium::sha256_nix32(&data).map_err(io::Error::other)? != info.nar_hash {
        return Err(invalid("store item hash mismatch"));
    }
    Ok(())
}

pub(super) fn check<'a>(
    root: &Path,
    items: impl Iterator<Item = &'a VerifiedNarInfo>,
    archives: Option<(&Path, &Path)>,
) -> io::Result<usize> {
    let mut missing = Vec::new();
    let mut total = 0;
    for info in items {
        if info.nar_size > install::MAX_OBJECT as u64 || total + info.nar_size > install::MAX_IMAGE
        {
            return Err(invalid("offline selection exceeds image budget"));
        }
        total += info.nar_size;
        let path = install::store_item(root, &info.path);
        match path.symlink_metadata() {
            Err(e) if e.kind() == io::ErrorKind::NotFound && archives.is_some() => {
                missing.push(info)
            }
            Err(e) => return Err(e),
            Ok(_) => verify(&path, info).map_err(|e| {
                io::Error::other(format!(
                    "existing store path differs from signed archive: {}: {e}",
                    info.path
                ))
            })?,
        }
    }
    if missing.is_empty() {
        return Ok(0);
    }
    let (cache, scratch) = archives.ok_or(invalid("missing archive directory"))?;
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
