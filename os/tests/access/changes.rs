//! Root-side changes in the disposable action guest. No paths, user names,
//! commands or rule text are accepted. Both policies are compiled from Nith.
use super::{input, invalid, record, uid};
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};

const POLICY: &str = "/etc/nixith/access.plan";
const STAGE: &str = "/etc/nixith/.access.next";
const ALLOWED: &[u8] = include_bytes!(env!("NX_TEST_PERMITTED"));
const REVOKED: &[u8] = include_bytes!(env!("NX_TEST_REVOKED"));

// Keep descriptors open across the conversation. Deleted inodes cannot be
// reused to disguise a replacement, even if the contents were put back.
struct Observed {
    file: File,
    changed: (i64, i64),
}

impl Observed {
    fn open(path: &str) -> io::Result<Self> {
        let file = input::open_input(path)?;
        let m = file.metadata()?;
        if !m.is_file() || m.uid() != 0 || m.nlink() != 1 || m.mode() & 0o022 != 0 {
            return Err(invalid());
        }
        Ok(Self {
            file,
            changed: (m.ctime(), m.ctime_nsec()),
        })
    }

    fn same(&self, path: &str) -> io::Result<bool> {
        let old = self.file.metadata()?;
        let now = fs::symlink_metadata(path)?;
        Ok(old.dev() == now.dev()
            && old.ino() == now.ino()
            && now.nlink() == 1
            && self.changed == (now.ctime(), now.ctime_nsec()))
    }
}

fn settled() -> bool {
    [STAGE, "/state/password.next"].iter().all(
        |path| matches!(fs::symlink_metadata(path), Err(e) if e.kind() == io::ErrorKind::NotFound),
    )
}

pub(super) struct Observation {
    policy: Observed,
    account: Observed,
}

impl Observation {
    pub(super) fn take() -> io::Result<Self> {
        let _read = record::write_lock()?;
        let policy = Observed::open(POLICY)?;
        let account = Observed::open("/etc/passwd")?;
        let data = input::read(POLICY, true).map_err(|_| invalid())?;
        if !settled() || (data != ALLOWED && data != REVOKED) {
            return Err(invalid());
        }
        Ok(Self { policy, account })
    }

    pub(super) fn unchanged(&self) -> bool {
        settled()
            && self.policy.same(POLICY).unwrap_or(false)
            && self.account.same("/etc/passwd").unwrap_or(false)
    }
}

pub(super) fn install(permit: bool) -> io::Result<()> {
    if uid()? != 0 {
        return Err(invalid());
    }
    let _writer = record::write_lock().map_err(|e| {
        if e.kind() == io::ErrorKind::WouldBlock {
            eprintln!("NX-POLICY busy");
        }
        e
    })?;
    let (from, to) = if permit {
        (REVOKED, ALLOWED)
    } else {
        (ALLOWED, REVOKED)
    };
    let read = || input::read(POLICY, true).map_err(|_| invalid());
    if read()? != from {
        return Err(invalid());
    }
    let original = Observed::open(POLICY)?;
    let dir = input::open_input("/etc/nixith")?;
    let m = dir.metadata()?;
    if !m.is_dir() || m.uid() != 0 || m.mode() & 0o022 != 0 {
        return Err(invalid());
    }
    match fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(STAGE)
    {
        Ok(mut next) => {
            next.write_all(to)?;
            next.set_permissions(fs::Permissions::from_mode(0o444))?;
            next.sync_all()?;
        }
        // No automatic approval on recovery. A root operator must repeat
        // the exact operation. Unknown stage entries remain untouched.
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
        Err(e) => return Err(e),
    }
    let stage = Observed::open(STAGE)?;
    if stage.file.metadata()?.mode() & 0o7777 != 0o444
        || input::read(STAGE, true).map_err(|_| invalid())? != to
    {
        return Err(invalid());
    }
    stage.file.sync_all()?;
    dir.sync_all()?;
    record::checkpoint("policy-staged")?;
    if !original.same(POLICY)? || read()? != from || !stage.same(STAGE)? {
        return Err(invalid());
    }
    fs::rename(STAGE, POLICY)?;
    record::checkpoint("policy-renamed")?;
    dir.sync_all()?;
    if read()? != to {
        return Err(invalid());
    }
    Ok(())
}
