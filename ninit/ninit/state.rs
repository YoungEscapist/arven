//! Shared disk format of the opt-in private and named user managers.
//! Only the owner may operate it. The plans and their programs must be trusted.
use std::fs::{self, File};
use std::io;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

// Linux UAPI asm/fcntl.h. On AArch64 bit 17 selects O_LARGEFILE.
pub const NOFOLLOW_NONBLOCK: i32 = {
    const O_NOFOLLOW: i32 = if cfg!(target_arch = "aarch64") {
        1 << 15
    } else {
        1 << 17
    };
    const O_NONBLOCK: i32 = 1 << 11;
    O_NOFOLLOW | O_NONBLOCK
};

unsafe extern "C" {
    fn geteuid() -> u32;
}

pub fn private_dir(path: &Path) -> io::Result<File> {
    if !path.symlink_metadata()?.is_dir() {
        return Err(io::Error::other(format!(
            "{}: expected a private directory owned by the current user",
            path.display()
        )));
    }
    let dir = File::options()
        .read(true)
        .custom_flags(NOFOLLOW_NONBLOCK)
        .open(path)?;
    let m = dir.metadata()?;
    // SAFETY: geteuid has no preconditions or failure cases on Linux.
    if !m.is_dir() || m.uid() != unsafe { geteuid() } || m.mode() & 0o077 != 0 {
        return Err(io::Error::other(format!(
            "{}: expected a private directory owned by the current user",
            path.display()
        )));
    }
    Ok(dir)
}

pub fn scope(dir: &File) -> io::Result<String> {
    let m = dir.metadata()?;
    Ok(format!("sandbox@{:x}.{:x}", m.dev(), m.ino()))
}

pub fn valid_session_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 64
        && name.bytes().enumerate().all(|(i, b)| {
            b.is_ascii_alphanumeric() || b == b'_' || (i > 0 && matches!(b, b'-' | b'.'))
        })
}

pub fn user_scope(name: &str, dir: &File) -> io::Result<String> {
    let m = dir.metadata()?;
    if m.uid() == 0 || !valid_session_name(name) {
        return Err(io::Error::other(
            "expected an ordinary user's named session",
        ));
    }
    Ok(format!("user@{name}:{:x}.{:x}", m.dev(), m.ino()))
}

pub fn number(name: &str) -> io::Result<u64> {
    name.parse::<u64>()
        .ok()
        .filter(|&n| n > 0 && n.to_string() == name)
        .ok_or_else(|| io::Error::other("invalid generation number"))
}

pub fn generation(root: &Path, id: u64) -> io::Result<PathBuf> {
    let parent = root.join("generations");
    private_dir(&parent)?;
    let dir = parent.join(id.to_string());
    let owner = private_dir(&dir)?.metadata()?.uid();
    for item in ["plan", "dispatch"] {
        let meta = dir.join(item).symlink_metadata()?;
        if !meta.is_file() || meta.uid() != owner || meta.mode() & 0o022 != 0 || meta.nlink() != 1 {
            return Err(io::Error::other(format!("invalid generation {id} {item}")));
        }
    }
    Ok(dir)
}

pub fn current(root: &Path) -> io::Result<u64> {
    let link = fs::read_link(root.join("current"))?;
    let id = number(
        link.to_str()
            .and_then(|s| s.strip_prefix("generations/"))
            .unwrap_or(""),
    )?;
    generation(root, id)?;
    Ok(id)
}
