//! Canonical NAR serialization from a private, static filesystem tree.
use crate::archive::{O_NOFOLLOW, O_NONBLOCK};
use crate::nar::{invalid, MAX_BYTES, MAX_DEPTH, MAX_NODES};
use std::fs::{self, OpenOptions};
use std::io::{self, Read};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::Path;

pub(crate) const BUFFER: usize = 64 * 1024;

struct Dump<F> {
    write: F,
    remaining: usize,
    left: usize,
    buffer: Vec<u8>,
}

impl<F: FnMut(&[u8]) -> io::Result<()>> Dump<F> {
    fn new(size: u64, write: F) -> io::Result<Self> {
        if size > MAX_BYTES || usize::try_from(size).is_err() || size % 8 != 0 {
            return Err(invalid("unsupported signed NAR size"));
        }
        Ok(Self {
            write,
            remaining: size as usize,
            left: MAX_NODES,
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
            .checked_sub(8)
            .and_then(|left| left.checked_sub(rounded))
            .ok_or_else(|| invalid("store item exceeds signed NarSize"))?;
        (self.write)(&len.to_le_bytes())?;
        Ok(rounded - len as usize)
    }

    fn pad(&mut self, count: usize) -> io::Result<()> {
        if count != 0 {
            (self.write)(&[0; 7][..count])?;
        }
        Ok(())
    }

    fn fields(&mut self, tokens: &[&[u8]]) -> io::Result<()> {
        for value in tokens {
            let pad = self.begin(value.len() as u64)?;
            (self.write)(value)?;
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
            (self.write)(&self.buffer[..n])?;
            left -= n;
        }
        if file.read(&mut [0])? != 0 {
            return Err(invalid("store file grew during verification"));
        }
        self.pad(pad)
    }

    fn node(&mut self, path: &Path, depth: usize) -> io::Result<()> {
        if self.left == 0 || depth > MAX_DEPTH {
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
            let mut file = OpenOptions::new()
                .read(true)
                .custom_flags(O_NOFOLLOW | O_NONBLOCK)
                .open(path)?;
            let opened = file.metadata()?;
            if !opened.is_file() || opened.len() != m.len() {
                return Err(invalid("store file changed during verification"));
            }
            self.contents(&mut file, m.len())?;
        } else {
            return Err(invalid("unsupported store object type"));
        }
        self.fields(&[b")"])
    }
}

/// Write a NAR in chunks bounded by a fixed buffer. The caller must control
/// the tree and its ancestors and prevent changes for the duration of the walk.
pub(crate) fn serialize(
    path: &Path,
    size: u64,
    write: impl FnMut(&[u8]) -> io::Result<()>,
) -> io::Result<()> {
    let mut dump = Dump::new(size, write)?;
    dump.fields(&[b"nix-archive-1"])?;
    dump.node(path, 0)?;
    if dump.remaining != 0 {
        return Err(invalid("store item shorter than signed NarSize"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reject_length_changes_and_reserve_padded_size_before_read() {
        let mut bytes = &b"1234"[..];
        let mut dump = Dump::new(16, |_: &[u8]| Ok(())).unwrap();
        assert!(dump.contents(&mut bytes, u64::MAX).is_err());
        assert!(dump.contents(&mut bytes, 9).is_err());
        assert_eq!(bytes, b"1234");
        assert_eq!(dump.remaining, 16);
        assert_eq!(
            dump.contents(&mut bytes, 3).unwrap_err().kind(),
            io::ErrorKind::InvalidData
        );
        let mut short = &b"abc"[..];
        assert_eq!(
            Dump::new(16, |_: &[u8]| Ok(()))
                .unwrap()
                .contents(&mut short, 4)
                .unwrap_err()
                .kind(),
            io::ErrorKind::UnexpectedEof
        );
    }
}
