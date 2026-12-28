//! Manager-owned UNIX listeners, independent of a single child lifetime.
//! Endpoints belong under trusted directories controlled by the manager.
use std::ffi::{c_char, CString};
use std::fs::{self, File};
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, RawFd};
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::os::unix::net::UnixListener;
use std::path::{Path, PathBuf};

unsafe extern "C" {
    fn geteuid() -> u32;
    fn umask(mode: u32) -> u32;
    fn ni_open_log(path: *const c_char) -> i32;
}

fn parent(path: &Path) -> io::Result<()> {
    let dir = path
        .parent()
        .ok_or_else(|| io::Error::other("missing parent"))?;
    let meta = dir.symlink_metadata()?;
    // SAFETY: Linux geteuid has no preconditions or failure cases.
    if !meta.is_dir()
        || (meta.uid() != unsafe { geteuid() } && meta.uid() != 0)
        || meta.mode() & 0o022 != 0
        || dir.canonicalize()? != dir
    {
        return Err(io::Error::other("expected a trusted endpoint directory"));
    }
    Ok(())
}

pub(super) fn log(path: &str) -> io::Result<File> {
    let path = Path::new(path);
    parent(path)?;
    match path.symlink_metadata() {
        Ok(meta) if !meta.is_file() || meta.nlink() != 1 => {
            return Err(io::Error::other("expected regular log file"));
        }
        Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e),
        _ => {}
    }
    let file = CString::new(path.as_os_str().as_encoded_bytes())?;
    // SAFETY: ni_open_log borrows the path and returns a freshly owned fd.
    let fd = unsafe { ni_open_log(file.as_ptr()) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    let file = unsafe { File::from_raw_fd(fd) };
    let meta = file.metadata()?;
    if !meta.is_file()
        || meta.nlink() != 1
        || meta.uid() != unsafe { geteuid() }
        || meta.mode() & 0o022 != 0
    {
        return Err(io::Error::other("expected manager-owned regular log file"));
    }
    Ok(file)
}

// A cleanup attempt is safe only while the original socket inode is still
// present at this path. Never remove a pathname in order to make bind work.
pub(super) fn identity(path: &Path) -> io::Result<(u64, u64)> {
    let m = path.symlink_metadata()?;
    if !m.file_type().is_socket() || m.nlink() != 1 {
        return Err(io::Error::other("expected UNIX socket without aliases"));
    }
    Ok((m.dev(), m.ino()))
}

pub(super) struct Bound {
    listener: UnixListener,
    path: PathBuf,
    id: (u64, u64),
}

impl Bound {
    pub fn bind(name: &str) -> io::Result<Self> {
        let path = Path::new(name);
        parent(path)?;
        // SAFETY: serving ninit is single-threaded. Restore the mask before
        // returning any error and before spawning any process.
        let old = unsafe { umask(0o177) };
        let listener = UnixListener::bind(path);
        unsafe { umask(old) };
        let listener = listener?;
        Ok(Self {
            id: identity(path)?,
            path: path.to_owned(),
            listener,
        })
    }

    pub fn descriptor(&self) -> io::Result<RawFd> {
        if identity(&self.path)? != self.id {
            return Err(io::Error::other("listener was replaced"));
        }
        Ok(self.listener.as_raw_fd())
    }
}

impl Drop for Bound {
    fn drop(&mut self) {
        if self.descriptor().is_ok() {
            let _ = fs::remove_file(&self.path);
        }
    }
}
