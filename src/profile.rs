//! Materialize a portable user project with its selected package lock.
//! No imports, system settings or activation. nit authenticates the catalogue.
use crate::{language, plan, read_text, state};
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Component, Path, PathBuf};

unsafe extern "C" {
    fn geteuid() -> u32;
}

fn pinned(file: &File) -> PathBuf {
    PathBuf::from(format!("/proc/self/fd/{}", file.as_raw_fd()))
}

// Open each component relative to the preceding directory. Both inputs
// are resolved against one parent even if the original path is moved.
fn anchor(file: &str) -> io::Result<(File, PathBuf)> {
    let path = Path::new(file);
    let name = path
        .file_name()
        .ok_or_else(|| io::Error::other("expected a file name"))?;
    let mut dir = File::open(if path.is_absolute() { "/" } else { "." })?;
    for part in path.parent().unwrap().components() {
        if matches!(part, Component::RootDir | Component::CurDir) {
            continue;
        }
        // Linux asm/fcntl.h, O_DIRECTORY differs on AArch64.
        let directory = if cfg!(target_arch = "aarch64") {
            1 << 14
        } else {
            1 << 16
        };
        dir = File::options()
            .read(true)
            .custom_flags(state::NOFOLLOW_NONBLOCK | directory)
            .open(pinned(&dir).join(part))?;
    }
    let child = pinned(&dir).join(name);
    Ok((dir, child))
}

fn read(file: &Path, kind: &str, mib: u64) -> Result<String, String> {
    // SAFETY: Linux geteuid has no preconditions or failure cases.
    let uid = unsafe { geteuid() };
    read_text(
        file.to_str().ok_or("expected a UTF-8 path")?,
        kind,
        mib,
        Some(uid),
    )
}

pub fn source(file: &str) -> Result<String, String> {
    let (_parent, path) = anchor(file).map_err(|e| format!("{file}: {e}"))?;
    read(&path, "source file", 2)
}

fn write(path: &Path, text: &str) -> io::Result<()> {
    File::options()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?
        .write_all(text.as_bytes())
}

pub fn export(file: &str, target: &str, out: &str) -> Result<Vec<crate::Unit>, String> {
    let (_input, path) = anchor(file).map_err(|e| format!("{file}: {e}"))?;
    let draft = read(&path, "source file", 2)?;
    let source = language::user_source(&draft, target)?;
    let catalog = read(&path.with_file_name("catalog.lock"), "catalogue lock", 1)?;

    let error = |e| format!("{out}: {e}");
    let (_output, dir) = anchor(out).map_err(error)?;
    fs::DirBuilder::new()
        .mode(0o700)
        .create(&dir)
        .map_err(error)?;
    let result = (|| {
        let entry = dir.join("profile.nith");
        write(&entry, &source).map_err(error)?;
        write(&dir.join("catalog.lock"), &catalog).map_err(error)?;
        // Use the ordinary loader on these exact copies, just as plan and
        // apply will. Validate even the unselected rows of the catalogue.
        let project = language::load_project(entry.to_str().ok_or("expected a UTF-8 path")?)?;
        let lock = project.lock.ok_or("user profile requires packages")?;
        write(&dir.join("nit.lock"), &lock).map_err(error)?;
        plan::write(&project.units, &dir.join("services")).map_err(error)?;
        Ok(project.units)
    })();
    if result.is_err() {
        let _ = fs::remove_dir_all(&dir);
    }
    result
}
