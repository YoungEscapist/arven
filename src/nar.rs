//! Streaming NAR reader for a private staging tree on Unix.
//! Format: https://nix.dev/manual/nix/latest/protocols/nix-archive/index.html
use std::ffi::OsStr;
use std::fs::{self, DirBuilder, File, Permissions};
use std::io::{self, BufRead, BufReader, Read, Take};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{symlink, DirBuilderExt, PermissionsExt};
use std::path::{Path, PathBuf};

const MAX_BYTES: u64 = 8 * 1024 * 1024 * 1024;
const MAX_NODES: usize = 100_000;
const MAX_DEPTH: usize = 128;

fn invalid(detail: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, detail)
}

/// Extract a single uncompressed NAR into a fresh private directory and
/// return its root, dest/object. The caller owns the directory on success.
///
/// The caller must authenticate the stream first, provide a trusted parent,
/// and ensure exclusive access to dest. Links, including absolute store paths,
/// are preserved verbatim. Never assume a returned link points inside dest.
pub fn extract<R: Read>(reader: R, dest: &Path, expected_nar_size: u64) -> io::Result<PathBuf> {
    if expected_nar_size > MAX_BYTES || expected_nar_size % 8 != 0 {
        return Err(invalid("invalid or oversized NAR"));
    }
    DirBuilder::new().mode(0o700).create(dest)?;
    let result = (|| {
        fs::set_permissions(dest, Permissions::from_mode(0o700))?;
        let root = dest.join("object");
        let mut archive = Archive {
            input: BufReader::new(reader).take(expected_nar_size),
            nodes_left: MAX_NODES,
        };
        archive.expect(b"nix-archive-1")?;
        archive.node(&root, 0)?;
        if archive.input.limit() != 0 || !archive.input.into_inner().fill_buf()?.is_empty() {
            return Err(invalid("NAR size mismatch or trailing bytes"));
        }
        Ok(root)
    })();
    if let Err(error) = &result {
        if let Err(cleanup) = fs::remove_dir_all(dest) {
            return Err(io::Error::other(format!(
                "{error}; staging cleanup: {cleanup}"
            )));
        }
    }
    result
}

struct Archive<R> {
    input: Take<BufReader<R>>,
    nodes_left: usize,
}

impl<R: Read> Archive<R> {
    fn length(&mut self, max: u64) -> io::Result<u64> {
        let mut word = [0; 8];
        self.input.read_exact(&mut word)?;
        let n = u64::from_le_bytes(word);
        if n > max || n > self.input.limit() {
            return Err(invalid("NAR field exceeds limit"));
        }
        Ok(n)
    }

    fn padding(&mut self, n: u64) -> io::Result<()> {
        let mut buf = [0; 8];
        self.input
            .read_exact(&mut buf[..((8 - n % 8) % 8) as usize])?;
        if buf != [0; 8] {
            return Err(invalid("nonzero NAR padding"));
        }
        Ok(())
    }

    fn field(&mut self, max: usize) -> io::Result<Vec<u8>> {
        let n = self.length(max as u64)?;
        let mut bytes = vec![0; n as usize];
        self.input.read_exact(&mut bytes)?;
        self.padding(n)?;
        Ok(bytes)
    }

    fn expect(&mut self, token: &[u8]) -> io::Result<()> {
        if self.field(token.len())? != token {
            return Err(invalid("unexpected NAR token"));
        }
        Ok(())
    }

    fn regular(&mut self, path: &Path) -> io::Result<()> {
        let mode = match self.field(10)?.as_slice() {
            b"executable" => {
                self.expect(b"")?;
                self.expect(b"contents")?;
                0o755
            }
            b"contents" => 0o644,
            _ => return Err(invalid("invalid NAR regular file")),
        };
        let size = self.length(MAX_BYTES)?;
        let mut file = File::create_new(path)?;
        if io::copy(&mut (&mut self.input).take(size), &mut file)? != size {
            return Err(invalid("truncated NAR contents"));
        }
        self.padding(size)?;
        file.set_permissions(Permissions::from_mode(mode))
    }

    fn node(&mut self, path: &Path, depth: usize) -> io::Result<()> {
        if depth > MAX_DEPTH || self.nodes_left == 0 {
            return Err(invalid("NAR tree exceeds limit"));
        }
        self.nodes_left -= 1;
        self.expect(b"(")?;
        self.expect(b"type")?;
        match self.field(9)?.as_slice() {
            b"regular" => self.regular(path)?,
            b"symlink" => {
                self.expect(b"target")?;
                let target = self.field(4095)?;
                if target.is_empty() || target.contains(&0) {
                    return Err(invalid("invalid NAR symlink target"));
                }
                symlink(OsStr::from_bytes(&target), path)?;
            }
            b"directory" => return self.directory(path, depth),
            _ => return Err(invalid("invalid NAR node type")),
        }
        self.expect(b")")
    }

    fn directory(&mut self, path: &Path, depth: usize) -> io::Result<()> {
        fs::create_dir(path)?;
        fs::set_permissions(path, Permissions::from_mode(0o755))?;
        let mut previous = Vec::new();
        loop {
            match self.field(5)?.as_slice() {
                b")" => return Ok(()),
                b"entry" => (),
                _ => return Err(invalid("invalid NAR directory entry")),
            }
            self.expect(b"(")?;
            self.expect(b"name")?;
            let name = self.field(255)?;
            // Each entry occupies a single new component. Only recurse into
            // directories created by this decoder, never an earlier symlink.
            if name <= previous
                || name == b"."
                || name == b".."
                || name.contains(&b'/')
                || name.contains(&0)
            {
                return Err(invalid("unsafe or unordered NAR name"));
            }
            self.expect(b"node")?;
            self.node(&path.join(OsStr::from_bytes(&name)), depth + 1)?;
            self.expect(b")")?;
            previous = name;
        }
    }
}
