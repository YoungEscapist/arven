//! Streaming NAR reader for a private staging tree on Unix.
//! Format: https://nix.dev/manual/nix/latest/protocols/nix-archive/index.html
use std::ffi::OsStr;
use std::fs::{self, DirBuilder, File, Permissions};
use std::io::{self, BufRead, BufReader, Read, Take};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{symlink, DirBuilderExt, PermissionsExt};
use std::path::{Path, PathBuf};

pub(crate) const MAX_BYTES: u64 = 8 * 1024 * 1024 * 1024;
pub(crate) const MAX_NODES: usize = 100_000;
pub(crate) const MAX_DEPTH: usize = 128;

pub(crate) fn invalid(detail: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, detail)
}

/// Extract a single uncompressed NAR into a fresh private directory and
/// return its root, dest/object. The caller owns the directory on success.
///
/// The caller must authenticate the stream first, provide a trusted parent,
/// and ensure exclusive access to dest. Links, including absolute store paths,
/// are preserved verbatim. Never assume a returned link points inside dest.
pub fn extract<R: Read>(reader: R, dest: &Path, expected_nar_size: u64) -> io::Result<PathBuf> {
    extract_with_sync(reader, dest, expected_nar_size, false)
}

pub(crate) fn extract_with_sync<R: Read>(
    reader: R,
    dest: &Path,
    expected_nar_size: u64,
    sync: bool,
) -> io::Result<PathBuf> {
    check_size(expected_nar_size)?;
    DirBuilder::new().mode(0o700).create(dest)?;
    let result = (|| {
        fs::set_permissions(dest, Permissions::from_mode(0o700))?;
        let root = dest.join("object");
        read_archive(reader, expected_nar_size, Target::Extract(&root, sync))?;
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

#[derive(Clone, Copy)]
pub(crate) enum Contents {
    Regular,
    Symlink,
}

type Inspect<'a> = dyn FnMut(Contents, &mut dyn Read) -> io::Result<()> + 'a;

enum Target<'a, 'callback> {
    Extract(&'a Path, bool),
    Inspect(&'a mut Inspect<'callback>),
}

/// Check the same NAR structure as extraction. The callback sees only file
/// contents and link targets, never padding or node names. It must read each
/// field to the end. Nothing is extracted and links remain literal bytes.
pub(crate) fn inspect<R: Read>(
    reader: R,
    expected_nar_size: u64,
    mut inspect: impl FnMut(Contents, &mut dyn Read) -> io::Result<()>,
) -> io::Result<()> {
    check_size(expected_nar_size)?;
    read_archive(reader, expected_nar_size, Target::Inspect(&mut inspect))
}

fn check_size(size: u64) -> io::Result<()> {
    if size > MAX_BYTES || size % 8 != 0 {
        return Err(invalid("invalid or oversized NAR"));
    }
    Ok(())
}

fn read_archive<R: Read>(reader: R, size: u64, target: Target<'_, '_>) -> io::Result<()> {
    let mut archive = Archive {
        input: BufReader::new(reader).take(size),
        nodes_left: MAX_NODES,
    };
    archive.expect(b"nix-archive-1")?;
    archive.node(target, 0)?;
    if archive.input.limit() != 0 || !archive.input.into_inner().fill_buf()?.is_empty() {
        return Err(invalid("NAR size mismatch or trailing bytes"));
    }
    Ok(())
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

    fn regular(&mut self, target: Target<'_, '_>) -> io::Result<()> {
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
        let mut contents = (&mut self.input).take(size);
        let file = match target {
            Target::Extract(path, sync) => {
                let mut file = File::create_new(path)?;
                io::copy(&mut contents, &mut file)?;
                Some((file, sync))
            }
            Target::Inspect(inspect) => {
                inspect(Contents::Regular, &mut contents)?;
                None
            }
        };
        if contents.limit() != 0 {
            return Err(invalid("truncated or unread NAR contents"));
        }
        self.padding(size)?;
        if let Some((file, sync)) = file {
            file.set_permissions(Permissions::from_mode(mode))?;
            if sync {
                file.sync_all()?;
            }
        }
        Ok(())
    }

    fn node(&mut self, destination: Target<'_, '_>, depth: usize) -> io::Result<()> {
        if depth > MAX_DEPTH || self.nodes_left == 0 {
            return Err(invalid("NAR tree exceeds limit"));
        }
        self.nodes_left -= 1;
        self.expect(b"(")?;
        self.expect(b"type")?;
        match self.field(9)?.as_slice() {
            b"regular" => self.regular(destination)?,
            b"symlink" => {
                self.expect(b"target")?;
                let target = self.field(4095)?;
                if target.is_empty() || target.contains(&0) {
                    return Err(invalid("invalid NAR symlink target"));
                }
                match destination {
                    Target::Extract(path, _) => symlink(OsStr::from_bytes(&target), path)?,
                    Target::Inspect(inspect) => {
                        let mut bytes = target.as_slice();
                        inspect(Contents::Symlink, &mut bytes)?;
                        if !bytes.is_empty() {
                            return Err(invalid("unread NAR symlink target"));
                        }
                    }
                }
            }
            b"directory" => return self.directory(destination, depth),
            _ => return Err(invalid("invalid NAR node type")),
        }
        self.expect(b")")
    }

    fn directory(&mut self, mut target: Target<'_, '_>, depth: usize) -> io::Result<()> {
        if let Target::Extract(path, _) = target {
            fs::create_dir(path)?;
            fs::set_permissions(path, Permissions::from_mode(0o755))?;
        }
        let mut previous = Vec::new();
        loop {
            match self.field(5)?.as_slice() {
                b")" => {
                    if let Target::Extract(path, true) = target {
                        File::open(path)?.sync_all()?;
                    }
                    return Ok(());
                }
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
            match &mut target {
                Target::Extract(path, sync) => {
                    let child = path.join(OsStr::from_bytes(&name));
                    self.node(Target::Extract(&child, *sync), depth + 1)?;
                }
                Target::Inspect(inspect) => self.node(Target::Inspect(*inspect), depth + 1)?,
            }
            self.expect(b")")?;
            previous = name;
        }
    }
}
