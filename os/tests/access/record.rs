//! Metadata shared by the console PAM fixture and the one-shot verdict.
//! The verdict process never reads the contents of the password file.
use std::fs;
use std::os::unix::fs::MetadataExt;

pub(super) const STORE: &str = "/state/password";

#[derive(Eq, PartialEq)]
pub(super) struct Version(u64, u64, i64, i64);

pub(super) fn private_directory() -> bool {
    fs::symlink_metadata("/state")
        .is_ok_and(|s| s.is_dir() && s.uid() == 0 && s.gid() == 0 && s.mode() & 0o7777 == 0o700)
}

// A cooperative writer (policy or password) and the last part of the
// diagnostic use the same root-only directory. No lock during a prompt.
#[cfg(all(doas_action, not(pam_module)))]
pub(super) fn write_lock() -> std::io::Result<fs::File> {
    let dir = super::input::open_input("/state")?;
    let m = dir.metadata()?;
    if !m.is_dir() || m.uid() != 0 || m.gid() != 0 || m.mode() & 0o7777 != 0o700 {
        return Err(std::io::Error::other("unexpected account directory"));
    }
    dir.try_lock()?;
    Ok(dir)
}

// Deterministic interruption points exist only in the dedicated test build.
// No timeout or missing marker is treated as an observed interruption.
#[cfg(all(doas_action, not(pam_module), access_menu))]
pub(super) fn checkpoint(_stage: &str) -> std::io::Result<()> {
    Ok(())
}

#[cfg(all(doas_action, not(pam_module), not(access_menu)))]
pub(super) fn checkpoint(stage: &str) -> std::io::Result<()> {
    let path = std::path::Path::new("/run/nx-action").join(stage);
    if path.try_exists()? {
        eprintln!("NX-UNIT waiting {stage}");
        for _ in 0..500 {
            if !path.try_exists()? {
                return Ok(());
            }
            std::thread::sleep(std::time::Duration::from_millis(10));
        }
        return Err(std::io::ErrorKind::TimedOut.into());
    }
    Ok(())
}

pub(super) fn unlocked() -> bool {
    matches!(fs::symlink_metadata("/run/nx-account-locked"), Err(e) if e.kind() == std::io::ErrorKind::NotFound)
}

pub(super) fn version() -> Option<Version> {
    if !private_directory() || !unlocked() {
        return None;
    }
    stamp(STORE)
}

pub(super) fn stamp(path: &str) -> Option<Version> {
    let m = fs::symlink_metadata(path).ok()?;
    (m.is_file()
        && m.uid() == 0
        && m.gid() == 0
        && m.nlink() == 1
        && m.mode() & 0o7777 == 0o600
        && (1..=256).contains(&m.len()))
    .then_some(Version(m.dev(), m.ino(), m.ctime(), m.ctime_nsec()))
}
