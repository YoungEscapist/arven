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

pub(super) fn unlocked() -> bool {
    matches!(fs::symlink_metadata("/run/nx-account-locked"), Err(e) if e.kind() == std::io::ErrorKind::NotFound)
}

pub(super) fn version() -> Option<Version> {
    if !private_directory() || !unlocked() {
        return None;
    }
    let m = fs::symlink_metadata(STORE).ok()?;
    (m.is_file()
        && m.uid() == 0
        && m.gid() == 0
        && m.nlink() == 1
        && m.mode() & 0o7777 == 0o600
        && (1..=256).contains(&m.len()))
    .then_some(Version(m.dev(), m.ino(), m.ctime(), m.ctime_nsec()))
}
