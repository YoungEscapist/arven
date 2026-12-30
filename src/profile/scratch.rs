use super::{cleanup, invalid, sync_dir};
use std::fs;
use std::io;
use std::os::unix::fs::DirBuilderExt;
use std::path::{Path, PathBuf};

// Never reclaim an unknown tree after a previous process was killed. Such
// leftovers are outside the profile history and disappear with the VM.
pub(super) struct Scratch {
    pub(super) path: PathBuf,
    removed: bool,
}

impl Scratch {
    pub(super) fn run<T>(
        root: &Path,
        operation: impl FnOnce(&Path) -> io::Result<T>,
    ) -> io::Result<T> {
        let mut work = Self::new(root)?;
        let result = operation(&work.path);
        let removal = work.remove().map_err(|e| {
            let context = if result.is_ok() {
                "profile operation completed. Cannot finish removing staging"
            } else {
                "cannot finish removing profile staging"
            };
            io::Error::other(format!("{context}: {e}"))
        });
        cleanup(result, removal)
    }

    fn remove(&mut self) -> io::Result<()> {
        fs::remove_dir_all(&self.path)?;
        self.removed = true;
        sync_dir(self.path.parent().unwrap())
    }

    pub(super) fn new(root: &Path) -> io::Result<Self> {
        for attempt in 0..1024 {
            let name = root.join(format!(".nit-work-{}-{attempt}", std::process::id()));
            match fs::DirBuilder::new().mode(0o700).create(&name) {
                Ok(()) => {
                    return Ok(Self {
                        path: name,
                        removed: false,
                    })
                }
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => (),
                Err(e) => return Err(e),
            }
        }
        Err(invalid("no free offline staging directory"))
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        if !self.removed {
            let _ = self.remove();
        }
    }
}
