use super::invalid;
use std::fs;
use std::io;
use std::os::unix::fs::DirBuilderExt;
use std::path::{Path, PathBuf};

// Never reclaim an unknown tree after a previous process was killed. Such
// leftovers are outside the profile history and disappear with the VM.
pub(super) struct Scratch(pub(super) PathBuf);

impl Scratch {
    pub(super) fn new(root: &Path) -> io::Result<Self> {
        for attempt in 0..1024 {
            let name = root.join(format!(".nit-work-{}-{attempt}", std::process::id()));
            match fs::DirBuilder::new().mode(0o700).create(&name) {
                Ok(()) => return Ok(Self(name)),
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => (),
                Err(e) => return Err(e),
            }
        }
        Err(invalid("no free offline staging directory"))
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
