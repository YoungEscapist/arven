//! Shared disk format of the opt-in, private Nith test manager.
//! Only the owner may operate it. The plans and their programs must be trusted.
use std::fs::{self, File};
use std::io;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

unsafe extern "C" {
    fn geteuid() -> u32;
}

pub fn private_dir(path: &Path) -> io::Result<File> {
    let m = path.symlink_metadata()?;
    // SAFETY: geteuid has no preconditions or failure cases on Linux.
    if !m.is_dir() || m.uid() != unsafe { geteuid() } || m.mode() & 0o077 != 0 {
        return Err(io::Error::other(format!(
            "{}: expected a private directory owned by the current user",
            path.display()
        )));
    }
    File::open(path)
}

pub fn scope(dir: &File) -> io::Result<String> {
    let m = dir.metadata()?;
    Ok(format!("sandbox@{:x}.{:x}", m.dev(), m.ino()))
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
    private_dir(&dir)?;
    for item in ["plan", "dispatch"] {
        if !dir.join(item).symlink_metadata()?.is_file() {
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
