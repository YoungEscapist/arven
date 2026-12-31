//! Bounded snapshots of one private Linux user directory. The wire order is
//! bytewise UTF-8 order of complete relative names, including directories.
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File, Metadata};
use std::io::{self, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Component, Path, PathBuf};

pub const MAX: usize = 16 * 1024 * 1024;
const MAX_ENTRIES: usize = 512;
const MAGIC: &[u8; 8] = b"NXHOME1\n";
const HEADER: usize = MAGIC.len() + 4;
const RECORD: usize = 7;
const DIR: u8 = 0;
const REGULAR: u8 = 1;
const EXEC: u8 = 2;

// Linux asm/fcntl.h. AArch64 overrides the generic x86 values.
#[cfg(target_arch = "aarch64")]
const NOFOLLOW: i32 = 1 << 15;
#[cfg(not(target_arch = "aarch64"))]
const NOFOLLOW: i32 = 1 << 17;
#[cfg(target_arch = "aarch64")]
const DIRECTORY: i32 = 1 << 14;
#[cfg(not(target_arch = "aarch64"))]
const DIRECTORY: i32 = 1 << 16;
const FLAGS: i32 = NOFOLLOW | (1 << 11); // O_NONBLOCK

unsafe extern "C" {
    fn geteuid() -> u32;
}

fn require(condition: bool, why: &'static str) -> io::Result<()> {
    if condition {
        Ok(())
    } else {
        Err(io::Error::other(why))
    }
}

fn split(name: &str) -> (&str, &str) {
    name.rsplit_once('/').unwrap_or(("", name))
}

fn check(name: &str, kind: u8, size: usize) -> io::Result<()> {
    require(
        name.len() <= 1024
            && !name.chars().any(char::is_control)
            && name
                .split('/')
                .enumerate()
                .all(|(i, part)| i < 16 && !matches!(part, "" | "." | "..") && part.len() <= 255),
        "invalid home path",
    )?;
    require(
        matches!(kind, REGULAR | EXEC) || (kind == DIR && size == 0),
        "invalid home record type or length",
    )?;
    require(
        name != "services.nith" || (kind != DIR && size <= 2 * 1024 * 1024),
        "services.nith must be a regular file up to 2 MiB",
    )
}

fn pinned(file: &File) -> PathBuf {
    PathBuf::from(format!("/proc/self/fd/{}", file.as_raw_fd()))
}

fn open_dir(path: &Path) -> io::Result<File> {
    File::options()
        .read(true)
        .custom_flags(FLAGS | DIRECTORY)
        .open(path)
}

fn private_root(root: &Path) -> io::Result<File> {
    // Open one component at a time. Never allow a symlink in the input path.
    require(!root.as_os_str().is_empty(), "missing home directory")?;
    let mut dir = open_dir(Path::new(if root.is_absolute() { "/" } else { "." }))?;
    for component in root.components() {
        match component {
            Component::Normal(name) => dir = open_dir(&pinned(&dir).join(name))?,
            Component::RootDir | Component::CurDir => (),
            _ => return Err(io::Error::other("invalid home directory")),
        }
    }
    let info = dir.metadata()?;
    // SAFETY: Linux geteuid has no preconditions or failure cases.
    let uid = unsafe { geteuid() };
    require(
        uid != 0 && info.uid() == uid && info.mode() & 0o7777 == 0o700,
        "expected your own private home directory (0700)",
    )?;
    Ok(dir)
}

fn unchanged(a: &Metadata, b: &Metadata) -> io::Result<()> {
    require(
        a.dev() == b.dev()
            && a.ino() == b.ino()
            && a.uid() == b.uid()
            && a.mode() == b.mode()
            && a.nlink() == b.nlink()
            && a.len() == b.len()
            && a.mtime() == b.mtime()
            && a.mtime_nsec() == b.mtime_nsec()
            && a.ctime() == b.ctime()
            && a.ctime_nsec() == b.ctime_nsec(),
        "home changed during save",
    )
}

// Hold each visited parent open. Only final basenames are resolved relative
// to those descriptors. File data is read directly into the sorted output.
struct Tree {
    dirs: BTreeMap<String, File>,
    entries: BTreeMap<String, (u8, Metadata)>,
    size: usize,
}

impl Tree {
    fn scan(&mut self, dir: File, prefix: String) -> io::Result<()> {
        let parent = dir.metadata()?;
        for entry in fs::read_dir(pinned(&dir))? {
            require(self.entries.len() < MAX_ENTRIES, "home exceeds 512 entries")?;
            let entry = entry?;
            let name = entry
                .file_name()
                .into_string()
                .map_err(|_| io::Error::other("non-UTF-8 home path"))?;
            let name = if prefix.is_empty() {
                name
            } else {
                format!("{prefix}/{name}")
            };
            let path = entry.path();
            let info = path.symlink_metadata()?;
            require(
                info.uid() == parent.uid() && info.dev() == parent.dev(),
                "foreign owner or filesystem in home",
            )?;
            let (kind, size) = if info.is_dir() {
                (DIR, 0)
            } else {
                require(
                    info.is_file() && info.nlink() == 1,
                    "expected a regular home file with no links",
                )?;
                require(info.len() <= MAX as u64, "home exceeds 16 MiB")?;
                (
                    if info.mode() & 0o111 != 0 {
                        EXEC
                    } else {
                        REGULAR
                    },
                    info.len() as usize,
                )
            };
            check(&name, kind, size)?;
            self.size += RECORD + name.len() + size;
            require(self.size <= MAX, "home exceeds 16 MiB")?;
            if kind == DIR {
                let child = open_dir(&path)?;
                unchanged(&info, &child.metadata()?)?;
                // Reserve its entry before descending, including for empty directories.
                require(
                    self.entries.insert(name.clone(), (kind, info)).is_none(),
                    "duplicate home entry",
                )?;
                self.scan(child, name)?;
            } else {
                require(
                    self.entries.insert(name, (kind, info)).is_none(),
                    "duplicate home entry",
                )?;
            }
        }
        unchanged(&parent, &dir.metadata()?)?;
        self.dirs.insert(prefix, dir);
        Ok(())
    }
}

pub fn pack(root: &Path) -> io::Result<Vec<u8>> {
    let dir = private_root(root)?;
    let before = dir.metadata()?;
    let mut tree = Tree {
        dirs: BTreeMap::new(),
        entries: BTreeMap::new(),
        size: HEADER,
    };
    tree.scan(dir, String::new())?;
    let mut out = Vec::with_capacity(tree.size);
    out.extend_from_slice(MAGIC);
    out.extend_from_slice(&(tree.entries.len() as u32).to_be_bytes());
    for (name, (kind, info)) in &tree.entries {
        let size = if *kind == DIR { 0 } else { info.len() as usize };
        out.push(*kind);
        out.extend_from_slice(&(name.len() as u16).to_be_bytes());
        out.extend_from_slice(&(size as u32).to_be_bytes());
        out.extend_from_slice(name.as_bytes());
        let (parent, base) = split(name);
        let path = pinned(&tree.dirs[parent]).join(base);
        if *kind != DIR {
            let mut file = File::options().read(true).custom_flags(FLAGS).open(&path)?;
            unchanged(info, &file.metadata()?)?;
            let offset = out.len();
            out.resize(offset + size, 0);
            file.read_exact(&mut out[offset..])?;
            unchanged(info, &file.metadata()?)?;
        }
    }
    // A later read can overlap a change to an earlier file. Recheck every
    // entry against the scan after reading all contents, without following
    // links. This is a consistency check, not a filesystem transaction.
    for (name, (_, info)) in &tree.entries {
        let (parent, base) = split(name);
        unchanged(
            info,
            &pinned(&tree.dirs[parent]).join(base).symlink_metadata()?,
        )?;
    }
    unchanged(&before, &private_root(root)?.metadata()?)?;
    Ok(out)
}

fn take<'a>(input: &mut &'a [u8], length: usize) -> io::Result<&'a [u8]> {
    let (slice, rest) = input
        .split_at_checked(length)
        .ok_or_else(|| io::Error::other("truncated home snapshot"))?;
    *input = rest;
    Ok(slice)
}

struct Entry<'a> {
    name: &'a str,
    kind: u8,
    body: &'a [u8],
}

fn decode(mut data: &[u8]) -> io::Result<Vec<Entry<'_>>> {
    require(data.len() <= MAX, "home exceeds 16 MiB")?;
    require(
        take(&mut data, MAGIC.len())? == MAGIC,
        "invalid home snapshot header",
    )?;
    let count = u32::from_be_bytes(take(&mut data, 4)?.try_into().unwrap()) as usize;
    require(count <= MAX_ENTRIES, "home exceeds 512 entries")?;
    let mut entries = Vec::with_capacity(count);
    let mut directories = BTreeSet::from([""]);
    let mut last = "";
    for _ in 0..count {
        let header = take(&mut data, RECORD)?;
        let kind = header[0];
        let length = u16::from_be_bytes([header[1], header[2]]) as usize;
        let size = u32::from_be_bytes(header[3..].try_into().unwrap()) as usize;
        let name = std::str::from_utf8(take(&mut data, length)?)
            .map_err(|_| io::Error::other("non-UTF-8 home path"))?;
        check(name, kind, size)?;
        require(
            name > last && directories.contains(split(name).0),
            "unordered, duplicate or unparented home entry",
        )?;
        if kind == DIR {
            directories.insert(name);
        }
        last = name;
        entries.push(Entry {
            name,
            kind,
            body: take(&mut data, size)?,
        });
    }
    require(data.is_empty(), "trailing bytes in home snapshot")?;
    Ok(entries)
}

pub fn validate(data: &[u8]) -> io::Result<()> {
    decode(data).map(drop)
}

pub fn restore(root: &Path, data: &[u8]) -> io::Result<()> {
    let entries = decode(data)?;
    let dir = private_root(root)?;
    require(
        fs::read_dir(pinned(&dir))?.next().is_none(),
        "home directory must be empty",
    )?;
    let mut dirs = BTreeMap::from([("", dir)]);
    for entry in entries {
        let (parent, base) = split(entry.name);
        let path = pinned(&dirs[parent]).join(base);
        if entry.kind == DIR {
            fs::DirBuilder::new().mode(0o700).create(&path)?;
            let child = open_dir(&path)?;
            child.set_permissions(fs::Permissions::from_mode(0o700))?;
            dirs.insert(entry.name, child);
        } else {
            let mut file = File::options()
                .write(true)
                .create_new(true)
                .mode(0o600)
                .custom_flags(FLAGS)
                .open(&path)?;
            file.write_all(entry.body)?;
            let mode = if entry.kind == EXEC { 0o700 } else { 0o600 };
            file.set_permissions(fs::Permissions::from_mode(mode))?;
        }
    }
    Ok(())
}

#[cfg(test)]
#[path = "payload_tests.rs"]
mod tests;
