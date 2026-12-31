//! Single-file guest edits. No persistent selections are made here.
use super::{journal, require};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::Path;

#[cfg(target_arch = "aarch64")]
pub(super) const O_NOFOLLOW: i32 = 1 << 15;
#[cfg(not(target_arch = "aarch64"))]
pub(super) const O_NOFOLLOW: i32 = 1 << 17;
pub(super) const O_NONBLOCK: i32 = 1 << 11;

pub fn bytes(path: &Path) -> io::Result<Vec<u8>> {
    limited(path, journal::MAX)
}

pub(super) fn limited(path: &Path, max: usize) -> io::Result<Vec<u8>> {
    let before = path.symlink_metadata()?;
    require(
        before.is_file() && before.len() <= max as u64,
        "invalid project file",
    )?;
    let stream = File::options()
        .read(true)
        .custom_flags(O_NOFOLLOW | O_NONBLOCK)
        .open(path)?;
    let info = stream.metadata()?;
    require(
        info.is_file()
            && info.ino() == before.ino()
            && info.dev() == before.dev()
            && info.len() == before.len(),
        "project file changed during open",
    )?;
    let mut result = Vec::with_capacity(info.len() as usize);
    stream.take(max as u64 + 1).read_to_end(&mut result)?;
    require(
        result.len() as u64 == info.len(),
        "project file changed during read",
    )?;
    Ok(result)
}

/// The caller holds the VM transaction lock across validation and replacement.
/// An unrelated editor might have saved new bytes during the plan. Refuse to
/// overwrite them. An interrupted writer leaves at worst an unused sibling.
pub fn replace(path: &Path, original: &[u8], proposed: &[u8]) -> io::Result<bool> {
    require(
        !proposed.is_empty() && proposed.len() <= journal::MAX,
        "invalid proposed source size",
    )?;
    let dir = path
        .parent()
        .ok_or_else(|| io::Error::other("missing project directory"))?;
    require(
        dir.symlink_metadata()?.is_dir(),
        "expected a real project directory",
    )?;
    // Only the two fixed entry names are suitable for a terminal diagnostic.
    let entry = match path.file_name().and_then(|name| name.to_str()) {
        Some("profile.nith") => "profile.nith",
        Some("system.nith") => "system.nith",
        _ => "project source",
    };
    let old = path.symlink_metadata()?;
    require(
        old.is_file() && old.nlink() == 1,
        &format!("expected a single regular {entry}"),
    )?;
    let check = || {
        let info = path.symlink_metadata()?;
        require(
            info.dev() == old.dev()
                && info.ino() == old.ino()
                && info.nlink() == 1
                && bytes(path)? == original,
            &format!("{entry} changed during validation, try again"),
        )
    };
    if proposed == original {
        check()?;
        return Ok(false);
    }
    let folder = File::open(dir)?;
    let mut stage = None;
    for id in 0..32 {
        let tmp = dir.join(format!(".nixith-source-{}-{id}", std::process::id()));
        match OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&tmp)
        {
            Ok(file) => {
                stage = Some((tmp, file));
                break;
            }
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
            Err(e) => return Err(e),
        }
    }
    let (tmp, mut file) = stage.ok_or_else(|| io::Error::other("no free source staging name"))?;
    let mut commit = || -> io::Result<()> {
        file.write_all(proposed)?;
        file.set_permissions(fs::Permissions::from_mode(old.mode() & 0o600))?;
        file.sync_all()?;
        check()?;
        fs::rename(&tmp, path)
    };
    if let Err(e) = commit() {
        let _ = fs::remove_file(&tmp);
        return Err(e);
    }
    folder
        .sync_all()
        .map_err(|e| io::Error::other(format!("{entry} changed but directory sync failed: {e}")))?;
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicUsize, Ordering};

    struct Dir(PathBuf);
    impl Dir {
        fn new() -> Self {
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            let name = format!(
                "nixith-edit-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            );
            let folder = std::env::temp_dir().join(name);
            fs::create_dir(&folder).unwrap();
            Self(folder)
        }
    }
    impl Drop for Dir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn unchanged_does_not_replace_and_changed_preserves_the_old_reader() {
        let d = Dir::new();
        let path = d.0.join("system.nith");
        fs::write(&path, "first").unwrap();
        let mut reader = File::open(&path).unwrap();
        assert!(!replace(&path, b"first", b"first").unwrap());
        assert_eq!(
            reader.metadata().unwrap().ino(),
            path.metadata().unwrap().ino()
        );
        assert!(replace(&path, b"first", b"second").unwrap());
        let mut old = String::new();
        reader.read_to_string(&mut old).unwrap();
        assert_eq!(old, "first");
        assert_eq!(bytes(&path).unwrap(), b"second");
        assert_eq!(path.metadata().unwrap().mode() & 0o077, 0);
        assert_eq!(fs::read_dir(&d.0).unwrap().count(), 1);
    }

    #[test]
    fn stale_source_and_links_are_never_overwritten() {
        let d = Dir::new();
        let path = d.0.join("system.nith");
        let alias = d.0.join("other");
        fs::write(&path, "newer").unwrap();
        assert!(replace(&path, b"older", b"draft").is_err());
        assert!(replace(&path, b"newer", b"").is_err());
        assert!(replace(&path, b"newer", &vec![0; journal::MAX + 1]).is_err());
        assert_eq!(fs::read_dir(&d.0).unwrap().count(), 1);
        symlink(&path, &alias).unwrap();
        assert!(bytes(&alias).is_err());
        assert!(replace(&alias, b"newer", b"draft").is_err());
        fs::remove_file(&alias).unwrap();
        fs::hard_link(&path, &alias).unwrap();
        assert!(replace(&path, b"newer", b"draft").is_err());
        assert_eq!(bytes(&path).unwrap(), b"newer");
    }

    #[test]
    fn report_the_entry_that_was_checked() {
        let d = Dir::new();
        for name in ["system.nith", "profile.nith"] {
            let path = d.0.join(name);
            fs::write(&path, "edited").unwrap();
            let stale = replace(&path, b"before", b"after").unwrap_err();
            assert_eq!(
                stale.to_string(),
                format!("{name} changed during validation, try again")
            );
            fs::hard_link(&path, d.0.join(format!("{name}.link"))).unwrap();
            let linked = replace(&path, b"edited", b"after").unwrap_err();
            assert_eq!(
                linked.to_string(),
                format!("expected a single regular {name}")
            );
            assert_eq!(bytes(&path).unwrap(), b"edited");
        }
    }

    #[test]
    fn interrupted_staging_name_is_left_alone() {
        let d = Dir::new();
        let path = d.0.join("system.nith");
        let tmp = d.0.join(format!(".nixith-source-{}-0", std::process::id()));
        fs::write(&path, "old").unwrap();
        fs::write(&tmp, "unfinished").unwrap();
        assert!(replace(&path, b"old", b"new").unwrap());
        assert_eq!(bytes(&path).unwrap(), b"new");
        assert_eq!(bytes(&tmp).unwrap(), b"unfinished");
    }
}
