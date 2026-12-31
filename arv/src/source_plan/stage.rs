//! Extract one authenticated build input into a fresh private directory.
use super::{output, recipe::Node};
use crate::{archive::O_NOFOLLOW, nar};
use std::fs::{File, OpenOptions};
use std::io;
use std::os::fd::AsRawFd;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Component, Path, PathBuf};

unsafe extern "C" {
    fn geteuid() -> u32;
}

fn fd_path(dir: &File) -> PathBuf {
    PathBuf::from(format!("/proc/self/fd/{}", dir.as_raw_fd()))
}

fn open_parent(path: &Path) -> io::Result<File> {
    let mut dir = File::open("/")?;
    for component in path.components() {
        let name = match component {
            Component::RootDir => continue,
            Component::Normal(name) => name,
            _ => return Err(io::Error::other("expected a staging path without '..'")),
        };
        // Open a single component relative to an already pinned directory.
        // Linux O_PATH lets us inspect the entry without opening a device
        // or following a link substituted during the walk.
        const O_PATH: i32 = 0o10000000;
        dir = OpenOptions::new()
            .read(true)
            .custom_flags(O_PATH | O_NOFOLLOW)
            .open(fd_path(&dir).join(name))?;
        if !dir.metadata()?.is_dir() {
            return Err(io::Error::other("expected a real staging parent directory"));
        }
    }

    let stat = dir.metadata()?;
    // SAFETY: this libc function takes no arguments.
    let uid = unsafe { geteuid() };
    // Only the owner of the parent or root may replace our newly created
    // entry. Sticky directories such as /tmp also protect our entry.
    if (stat.uid() != uid && stat.uid() != 0)
        || (stat.mode() & 0o022 != 0 && stat.mode() & 0o1000 == 0)
    {
        return Err(io::Error::other("staging parent permits entry replacement"));
    }
    Ok(dir)
}

pub(super) fn extract(node: &Node<'_>, inputs: &Path, requested: &Path) -> Result<(), String> {
    let bytes = output::read_nar(node, inputs)?;
    let path_error = |e| format!("{}: {e}", requested.display());
    let absolute = std::path::absolute(requested).map_err(path_error)?;
    let name = absolute
        .file_name()
        .ok_or("expected a new staging directory")?;
    let parent = open_parent(absolute.parent().unwrap()).map_err(path_error)?;
    // The pinned parent stays open through extraction and failure cleanup.
    // nar::extract claims the leaf with mkdir and cleans up only its own tree.
    nar::extract(bytes.as_slice(), &fd_path(&parent).join(name), node.size)
        .map(|_| ())
        .map_err(path_error)
}
