//! Materialise a verified closure in a *fresh*, relocatable image root.
//! All ancestors of the output and the archive cache must be trusted.
use crate::{
    lock::Selection,
    nar,
    narinfo::{self, VerifiedNarInfo},
    sodium,
};
use std::collections::BTreeMap;
use std::ffi::{c_char, c_int, c_uint, c_void, CString};
use std::fs;
use std::io;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{symlink, DirBuilderExt, PermissionsExt};
use std::path::{Path, PathBuf};

const MAX_OBJECT: usize = 128 << 20;
const MAX_IMAGE: u64 = 1024 << 20;

#[link(name = "zstd")]
unsafe extern "C" {
    fn ZSTD_decompress(out: *mut c_void, cap: usize, input: *const c_void, size: usize) -> usize;
    fn ZSTD_isError(code: usize) -> c_uint;
}

unsafe extern "C" {
    fn renameat2(
        from_fd: c_int,
        from: *const c_char,
        to_fd: c_int,
        to: *const c_char,
        flags: c_uint,
    ) -> c_int;
}

fn publish(staging: &Path, root: &Path) -> io::Result<()> {
    let a = CString::new(staging.as_os_str().as_bytes())?;
    let b = CString::new(root.as_os_str().as_bytes())?;
    // Linux AT_FDCWD and RENAME_NOREPLACE. A concurrent install must never
    // replace a previously published directory, even if it is empty.
    if unsafe { renameat2(-100, a.as_ptr(), -100, b.as_ptr(), 1) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn checked_archive(cache: &Path, info: &VerifiedNarInfo) -> Result<Vec<u8>, String> {
    let size = usize::try_from(info.nar_size).map_err(|_| "NAR exceeds host size")?;
    if size > MAX_OBJECT || size % 8 != 0 || info.compression != "zstd" {
        return Err("unsupported NAR size or compression".into());
    }
    let file = cache.join(&info.url);
    let encoded = narinfo::read_cache_file(&file, "archive", MAX_OBJECT)?;
    let mut decoded = vec![0u8; size];
    // SAFETY: two live, disjoint slices. libzstd receives their exact sizes.
    let n = unsafe {
        ZSTD_decompress(
            decoded.as_mut_ptr().cast(),
            decoded.len(),
            encoded.as_ptr().cast(),
            encoded.len(),
        )
    };
    if unsafe { ZSTD_isError(n) } != 0 || n != size {
        return Err(format!(
            "invalid zstd stream or NarSize: {}",
            file.display()
        ));
    }
    if sodium::sha256_nix32(&decoded)? != info.nar_hash {
        return Err(format!("NarHash mismatch: {}", file.display()));
    }
    Ok(decoded)
}

fn io_err(e: io::Error) -> String {
    e.to_string()
}

fn store_item(root: &Path, path: &str) -> PathBuf {
    // All paths have already passed the StorePath grammar and signature checks.
    root.join("nix/store").join(&path["/nix/store/".len()..])
}

fn expose(root: &Path, profile: &Path, store_path: &str) -> io::Result<()> {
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
            symlink(target, profile.join("bin").join(name))?;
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
    let profile = staging.join("profiles/1");
    fs::create_dir_all(&store).map_err(io_err)?;
    fs::create_dir_all(profile.join("bin")).map_err(io_err)?;
    let tmp = staging.join(".extract");
    let mut paths = String::new();
    for info in closure.values() {
        let data = checked_archive(cache, info)
            .map_err(|e| narinfo::cache_error(&selection.roots, &info.path, e))?;
        let item = nar::extract(data.as_slice(), &tmp, info.nar_size).map_err(io_err)?;
        fs::rename(item, store_item(staging, &info.path)).map_err(io_err)?;
        fs::remove_dir(&tmp).map_err(io_err)?;
        paths.push_str(&info.path);
        paths.push('\n');
    }
    for path in &selection.roots {
        expose(staging, &profile, path).map_err(|e| format!("{path}: {e}"))?;
    }
    fs::write(profile.join("paths"), paths).map_err(io_err)?;
    fs::write(profile.join("nit.lock"), &selection.lock).map_err(io_err)?;
    symlink("profiles/1", staging.join("profile")).map_err(io_err)?;
    Ok(())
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
