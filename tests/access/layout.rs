//! Expected diagnostic layout of each RAM-only PAM fixture.
use std::os::unix::fs::MetadataExt;
use std::path::Path;

pub(super) const ACTION: &str = "/libexec/nixith/identity";

pub(super) fn expected_action() -> bool {
    let path = Path::new(ACTION);
    if cfg!(any(
        bench_action,
        doas_action,
        all(validate_sudo, console_sudo_session)
    )) {
        path.symlink_metadata().is_ok_and(|s| {
            s.is_file()
                && s.uid() == 0
                && s.gid() == 0
                && s.nlink() == 1
                && s.mode() & 0o7777 == 0o755
        })
    } else {
        matches!(path.symlink_metadata(), Err(e) if e.kind() == std::io::ErrorKind::NotFound)
    }
}
