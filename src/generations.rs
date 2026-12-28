//! Private generation storage shared with ninit --sandbox-manager.
use crate::{plan, Unit};
use std::fs::{self, File};
use std::io;
use std::os::unix::fs::{symlink, DirBuilderExt};
use std::path::Path;

fn mkdir(path: &Path) -> io::Result<()> {
    fs::DirBuilder::new().mode(0o700).create(path)
}

pub fn sync(path: &Path) -> io::Result<()> {
    File::open(path)?.sync_all()
}

pub fn init(root: &Path, units: &[Unit]) -> io::Result<()> {
    mkdir(root)?;
    mkdir(&root.join("generations"))?;
    write(root, 1, units)?;
    symlink("generations/1", root.join("current"))?;
    sync(root)?;
    sync(
        root.parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or(Path::new(".")),
    )
}

fn write(root: &Path, id: u64, units: &[Unit]) -> io::Result<()> {
    let dir = root.join("generations").join(id.to_string());
    plan::write(units, &dir)?;
    for item in ["plan", "dispatch"] {
        sync(&dir.join(item))?;
    }
    sync(&dir)?;
    sync(&root.join("generations"))
}
