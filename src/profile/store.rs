//! Read-only verification of installed paths against signed NARs.
//! Encode symlink targets as bytes, never resolve them against the host.
use super::{directory, invalid, Selection};
use crate::{install, narinfo::VerifiedNarInfo, sodium};
use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::{self, Read};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;

#[cfg(test)]
mod tests;

const BUFFER: usize = 64 * 1024;

struct Dump {
    hash: sodium::Sha256,
    remaining: usize,
    left: usize,
    buffer: Vec<u8>,
}

impl Dump {
    fn new(size: u64) -> io::Result<Self> {
        if size > install::MAX_OBJECT as u64 || size % 8 != 0 {
            return Err(invalid("unsupported signed NAR size"));
        }
        Ok(Self {
            hash: sodium::Sha256::new().map_err(io::Error::other)?,
            remaining: size as usize,
            left: 100_000,
            buffer: vec![0; BUFFER],
        })
    }

    fn begin(&mut self, len: u64) -> io::Result<usize> {
        // Charge the length word, payload and zero padding before any file I/O.
        // The signed object budget bounds the conversion and rounding below.
        if len > self.remaining as u64 {
            return Err(invalid("store item exceeds signed NarSize"));
        }
        let rounded = (len as usize).next_multiple_of(8);
        self.remaining = self
            .remaining
            .checked_sub(8 + rounded)
            .ok_or_else(|| invalid("store item exceeds signed NarSize"))?;
        self.hash
            .update(&len.to_le_bytes())
            .map_err(io::Error::other)?;
        Ok(rounded - len as usize)
    }

    fn pad(&mut self, count: usize) -> io::Result<()> {
        if count != 0 {
            self.hash
                .update(&[0; 7][..count])
                .map_err(io::Error::other)?;
        }
        Ok(())
    }

    fn fields(&mut self, tokens: &[&[u8]]) -> io::Result<()> {
        for value in tokens {
            let pad = self.begin(value.len() as u64)?;
            self.hash.update(value).map_err(io::Error::other)?;
            self.pad(pad)?;
        }
        Ok(())
    }

    fn contents(&mut self, file: &mut impl Read, len: u64) -> io::Result<()> {
        let pad = self.begin(len)?;
        let mut left = len as usize;
        while left > 0 {
            let n = left.min(BUFFER);
            file.read_exact(&mut self.buffer[..n])?;
            self.hash
                .update(&self.buffer[..n])
                .map_err(io::Error::other)?;
            left -= n;
        }
        if file.read(&mut [0])? != 0 {
            return Err(invalid("store file grew during verification"));
        }
        self.pad(pad)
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
            self.contents(&mut File::open(path)?, m.len())?;
        } else {
            return Err(invalid("unsupported store object type"));
        }
        self.fields(&[b")"])
    }
}

fn nar_hash(path: &Path, size: u64) -> io::Result<String> {
    let mut dump = Dump::new(size)?;
    dump.fields(&[b"nix-archive-1"])?;
    dump.node(path, 0)?;
    if dump.remaining != 0 {
        return Err(invalid("store item shorter than signed NarSize"));
    }
    dump.hash.finish().map_err(io::Error::other)
}

fn verify(path: &Path, info: &VerifiedNarInfo) -> io::Result<()> {
    directory(path)?;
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
