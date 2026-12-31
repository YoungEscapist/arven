//! Wire format and checks common to both ends of a disposable test socket.
//! No terminal, policy engine or password-handling code belongs here.
use crate::input;
use std::fs;
use std::io::{self, Read};
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::{Duration, Instant};

#[cfg(not(nx_pair_test))]
const PRODUCT: &str = "NixithVerifyTest1";
#[cfg(nx_pair_test)]
const PRODUCT: &str = "NixithPairTest01";
pub(super) const ANSWER_LIMIT: Duration = Duration::from_secs(45);
pub(super) const CHANNEL: &str = "/run/nx-verify.sock";
pub(super) const QUERIES: [[&str; 2]; 4] = [
    ["/bin/id", "-u"],
    ["/bin/uname", "-r"],
    ["/bin/id", "-g"],
    ["/bin/sh", ""],
];

unsafe extern "C" {
    fn getuid() -> u32;
    fn geteuid() -> u32;
    fn getgid() -> u32;
    fn getegid() -> u32;
}

pub(super) fn invalid() -> io::Error {
    io::ErrorKind::PermissionDenied.into()
}

pub(super) fn context(id: u32) -> io::Result<()> {
    // SAFETY: Linux's real and effective ID queries take no arguments.
    let ids = unsafe { [getuid(), geteuid(), getgid(), getegid()] };
    if ids != [id; 4]
        || !fs::read_to_string("/proc/self/status")?
            .lines()
            .any(|s| s == "NoNewPrivs:\t1")
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != PRODUCT
        || input::read("/etc/nixith/role", true).as_deref() != Ok(b"system\n")
        || input::read("/etc/nixith/volume", true).as_deref() != Ok(b"NX-LUKS2-1\n")
        || Path::new("/etc/shadow").try_exists()?
        || Path::new("/bin/sudo").try_exists()?
        || Path::new("/libexec/nixith/identity").try_exists()?
    {
        return Err(invalid());
    }
    Ok(())
}

pub(super) fn arguments(index: u8) -> Option<Vec<String>> {
    let row = QUERIES.get(usize::from(index))?;
    Some(
        row.iter()
            .filter(|s| !s.is_empty())
            .map(|s| (*s).into())
            .collect(),
    )
}

// A size bound alone would allow a slow sender to restart the wait for
// every byte. A complete packet shares one absolute deadline.
pub(super) fn receive(
    socket: &mut UnixStream,
    buffer: &mut [u8],
    timeout: Duration,
    eof: bool,
) -> io::Result<usize> {
    let deadline = Instant::now() + timeout;
    let mut used = 0;
    while used < buffer.len() {
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(io::ErrorKind::TimedOut.into());
        }
        socket.set_read_timeout(Some(left))?;
        let count = socket.read(&mut buffer[used..])?;
        if Instant::now() >= deadline {
            return Err(io::ErrorKind::TimedOut.into());
        }
        if count == 0 {
            return if eof { Ok(used) } else { Err(invalid()) };
        }
        used += count;
    }
    if eof {
        Err(invalid())
    } else {
        Ok(used)
    }
}

pub(super) fn listener_id(first: bool) -> io::Result<(u64, u64)> {
    let dir = fs::symlink_metadata("/run")?;
    if !dir.is_dir() || dir.uid() != 0 || dir.gid() != 0 || dir.mode() & 0o7022 != 0 {
        return Err(invalid());
    }
    let m = fs::symlink_metadata(CHANNEL)?;
    let permissions = (m.gid(), m.mode() & 0o7777);
    if !m.file_type().is_socket()
        || m.dev() != dir.dev()
        || m.uid() != 0
        || m.nlink() != 1
        || !(permissions == (1000, 0o660) || first && matches!(permissions, (0 | 1000, 0o600)))
    {
        return Err(invalid());
    }
    Ok((m.dev(), m.ino()))
}
