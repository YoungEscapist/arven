//! Materialise a verified closure in a *fresh*, relocatable image root.
//! All ancestors of the output and the archive cache must be trusted.
use crate::{
    archive,
    lock::Selection,
    narinfo::{self, VerifiedNarInfo},
};
use std::collections::BTreeMap;
use std::ffi::{c_char, c_int, c_uint, CString, OsStr};
use std::fs;
use std::io;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
use std::path::{Path, PathBuf};

pub(crate) const MAX_OBJECT: usize = 128 << 20;
pub(crate) const MAX_IMAGE: u64 = 1024 << 20;

unsafe extern "C" {
    fn renameat2(
        from_fd: c_int,
        from: *const c_char,
        to_fd: c_int,
        to: *const c_char,
        flags: c_uint,
    ) -> c_int;
}

pub(crate) fn publish(staging: &Path, root: &Path) -> io::Result<()> {
    let a = CString::new(staging.as_os_str().as_bytes())?;
    let b = CString::new(root.as_os_str().as_bytes())?;
    // Linux AT_FDCWD and RENAME_NOREPLACE. A concurrent install must never
    // replace a previously published directory, even if it is empty.
    if unsafe { renameat2(-100, a.as_ptr(), -100, b.as_ptr(), 1) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

pub(crate) fn extract_archive(
    cache: &Path,
    info: &VerifiedNarInfo,
    dest: &Path,
    sync: bool,
) -> Result<PathBuf, String> {
    if info.nar_size > MAX_OBJECT as u64 || info.nar_size % 8 != 0 || info.compression != "zstd" {
        return Err("unsupported NAR size or compression".into());
    }
    archive::extract(&cache.join(&info.url), info, MAX_OBJECT as u64, dest, sync)
}

fn io_err(e: io::Error) -> String {
    e.to_string()
}

pub(crate) fn store_item(root: &Path, path: &str) -> PathBuf {
    // All paths have already passed the StorePath grammar and signature checks.
    root.join("nix/store").join(&path["/nix/store/".len()..])
}

pub(crate) fn binaries(
    root: &Path,
    store_path: &str,
    mut visit: impl FnMut(&OsStr, &Path) -> io::Result<()>,
) -> io::Result<()> {
    let item = store_item(root, store_path);
    // Inspect only real directories. Following absolute links during image
    // construction would resolve them against the host instead of the image.
    if !item.symlink_metadata()?.is_dir() {
        return Err(io::Error::other("package root must be a directory"));
    }
    let bin = item.join("bin");
    match bin.symlink_metadata() {
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
        Ok(meta) if meta.is_dir() => (),
        _ => return Err(io::Error::other("expected real bin directory")),
    }
    for entry in fs::read_dir(bin)? {
        let entry = entry?;
        let meta = entry.path().symlink_metadata()?;
        if meta.is_symlink() || (meta.is_file() && meta.permissions().mode() & 0o111 != 0) {
            let name = entry.file_name();
            let target = Path::new(store_path).join("bin").join(&name);
            visit(&name, &target)?;
        }
    }
    Ok(())
}

fn build(
    staging: &Path,
    cache: &Path,
    selection: &Selection<'_>,
    closure: &BTreeMap<String, VerifiedNarInfo>,
) -> Result<(), String> {
    let store = staging.join("nix/store");
    fs::create_dir_all(&store).map_err(io_err)?;
    let tmp = staging.join(".extract");
    for info in closure.values() {
        let item = extract_archive(cache, info, &tmp, false)
            .map_err(|e| narinfo::cache_error(&selection.roots, &info.path, e))?;
        fs::rename(item, store_item(staging, &info.path)).map_err(io_err)?;
        fs::remove_dir(&tmp).map_err(io_err)?;
    }
    crate::profile::initialize(staging, &selection.lock, closure).map_err(io_err)
}

pub fn install(
    root: &Path,
    cache: &Path,
    selection: &Selection<'_>,
    closure: &BTreeMap<String, VerifiedNarInfo>,
) -> Result<(), String> {
    let name = root.file_name().ok_or("choose a fresh image directory")?;
    let parent = root
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let parent = parent.canonicalize().map_err(io_err)?;
    let root = parent.join(name);
    if root.starts_with("/nix") || root.try_exists().map_err(io_err)? || root.is_symlink() {
        return Err("image root must be new and outside /nix".into());
    }
    let total = closure
        .values()
        .try_fold(0u64, |n, info| n.checked_add(info.nar_size));
    if total.is_none_or(|n| n > MAX_IMAGE) {
        return Err("image exceeds 1 GiB prototype limit".into());
    }
    let staging = parent.join(format!(".nit-install-{}", std::process::id()));
    fs::DirBuilder::new()
        .mode(0o700)
        .create(&staging)
        .map_err(io_err)?;
    let result = build(&staging, cache, selection, closure)
        .and_then(|_| publish(&staging, &root).map_err(io_err));
    if result.is_err() {
        fs::remove_dir_all(&staging)
            .map_err(|e| format!("cannot clean {}: {e}", staging.display()))?;
    }
    result
}
