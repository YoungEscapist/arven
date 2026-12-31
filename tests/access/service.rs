//! Only the dedicated Nith service guest has an inherited listener.
//! The manager keeps that listener across restarts. A connection already
//! accepted by the dead verifier is never reused.
use super::{action, invalid, uid, verify, PATH};
use std::fs;
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::fs::{chown, FileTypeExt, MetadataExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::time::{Duration, Instant};

// A per-read socket timeout alone allows each fragment to restart the wait.
// Give the prefix, length and entire argument frame a single budget.
pub(super) struct Frame<'a> {
    stream: &'a UnixStream,
    until: Instant,
}

impl<'a> Frame<'a> {
    pub(super) fn new(stream: &'a UnixStream) -> Self {
        Self {
            stream,
            until: Instant::now() + Duration::from_secs(2),
        }
    }
}

impl Read for Frame<'_> {
    fn read(&mut self, data: &mut [u8]) -> io::Result<usize> {
        let left = self.until.saturating_duration_since(Instant::now());
        if !left.is_zero() {
            self.stream.set_read_timeout(Some(left))?;
            match self.stream.read(data) {
                Err(e)
                    if matches!(
                        e.kind(),
                        io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                    ) => {}
                result if Instant::now() < self.until => return result,
                _ => {}
            }
        }
        eprintln!("NX-SERVICE frame expired");
        Err(io::ErrorKind::TimedOut.into())
    }
}

unsafe extern "C" {
    fn nx_managed_fds() -> i32;
    fn nx_system_manager(fd: i32) -> i32;
}

pub(super) fn manager_peer(stream: &UnixStream) -> io::Result<()> {
    // SO_PEERCRED on the client sees the process that called listen.
    // SAFETY: stream owns a connected Unix domain socket.
    if unsafe { nx_system_manager(stream.as_raw_fd()) } != 1 {
        return Err(invalid());
    }
    Ok(())
}

fn socket(first: bool) -> io::Result<(u64, u64)> {
    let meta = fs::symlink_metadata(PATH)?;
    let access = (meta.gid(), meta.mode() & 0o7777);
    if !meta.file_type().is_socket()
        || meta.uid() != 0
        || meta.nlink() != 1
        || !(access == (1000, 0o660) || first && matches!(access, (0 | 1000, 0o600)))
    {
        return Err(invalid());
    }
    Ok((meta.dev(), meta.ino()))
}

pub(super) fn serve() -> io::Result<()> {
    if uid()? != 0
        || std::env::var("UNIT_SV_LISTEN_FD").as_deref() != Ok("4")
        || std::env::var("UNIT_SV_READY_FD").as_deref() != Ok("3")
        || !fs::read_to_string("/proc/self/status")?
            .lines()
            .any(|s| s == "NoNewPrivs:\t1")
        || fs::read_link("/proc/1/ns/net")? == fs::read_link("/proc/self/ns/net")?
    {
        return Err(invalid());
    }
    // SAFETY: the C helper inspects the fixed inherited fd numbers only.
    if unsafe { nx_managed_fds() } != 1 {
        return Err(invalid());
    }
    #[cfg(access_paired)]
    {
        if !crate::paired::consistent() {
            eprintln!("NX-PAIRED mismatch");
            return Err(invalid());
        }
        eprintln!("NX-PAIRED 544 ok pid={}", std::process::id());
    }
    // SAFETY: these are the manager's readiness stream and listening socket,
    // inherited on exec and owned by this single-threaded service.
    let mut ready = unsafe { UnixStream::from_raw_fd(3) };
    let listener = unsafe { UnixListener::from_raw_fd(4) };
    if listener.local_addr()?.as_pathname() != Some(Path::new(PATH)) {
        return Err(invalid());
    }
    let id = socket(true)?;
    let _lease = action::acquire()?;
    action::clean()?;
    // Only the manager and its supervised process may modify this entry.
    // Group membership permits a connection, never the action itself.
    chown(PATH, None, Some(1000))?;
    fs::set_permissions(PATH, fs::Permissions::from_mode(0o660))?;
    if socket(false)? != id {
        return Err(invalid());
    }
    eprintln!("NX-SERVICE ready pid={}", std::process::id());
    ready.write_all(b"r")?;
    drop(ready);
    loop {
        let (stream, _) = listener.accept()?;
        if socket(false)? != id {
            return Err(invalid());
        }
        // Each peer gets a new protocol exchange, fresh PAM handle and
        // policy observation. Disconnections do not exhaust the restart
        // budget. An interrupted action must be retired on a clean start.
        if verify(stream).is_err() {
            eprintln!("NX-SERVICE request lost");
        }
        #[cfg(access_paired)]
        if !crate::paired::healthy() {
            return Err(invalid());
        }
        action::clean()?;
    }
}
