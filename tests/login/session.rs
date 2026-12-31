//! Disposable installed-system experiment. The only possible operation is
//! a fresh PAM verdict. A query selects a table entry, never an executable.
#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
#[cfg(not(all(access_paired, access_service, access_pam_lab, access_console_lab)))]
compile_error!("verification requires the complete test build");
#[cfg(any(doas_action, access_menu, nx_login_client, nx_login_module))]
compile_error!("a verdict cannot be linked with an action or login");

extern crate nith_access;
#[path = "../../access/input.rs"]
mod input;
#[path = "../access/paired.rs"]
mod paired;
#[path = "../../access/policy.rs"]
#[allow(dead_code)]
mod policy;
#[path = "../access/unit_snapshot.rs"]
#[allow(dead_code)]
mod unit_snapshot;

mod wire;
use policy::{Policy, Verdict};
use std::ffi::{c_char, c_int, c_void, CString};
use std::fs;
use std::io::{self, Write};
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::fs::{chown, MetadataExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::process::ExitCode;
use std::time::Duration;
use wire::{arguments, context, invalid, listener_id, receive, CHANNEL};

const PLAN: &str = "/etc/nixith/access.plan";
const LOGIN: &str = "/run/nixith-settings/user";

#[link(name = "sodium")]
unsafe extern "C" {
    fn nx_managed_fds() -> c_int;
    fn nx_peer_uid(fd: c_int) -> c_int;
    fn nx_peer_open(fd: c_int) -> c_int;
    fn nx_console_login(user: *const c_char, password: *const u8, length: usize) -> c_int;
    fn sodium_memzero(ptr: *mut c_void, len: usize);
}

#[derive(PartialEq, Eq)]
struct FileId(u64, u64, i64, i64, u64);

fn stamp(path: &str) -> Option<FileId> {
    let m = fs::symlink_metadata(path).ok()?;
    (m.is_file()
        && m.uid() == 0
        && m.gid() == 0
        && m.nlink() == 1
        && m.mode() & 0o7022 == 0
        && (1..=65536).contains(&m.len())
        && (!path.starts_with("/state/") || m.mode() & 0o7777 == 0o600))
        .then_some(FileId(m.dev(), m.ino(), m.ctime(), m.ctime_nsec(), m.len()))
}

fn stamps() -> Option<Vec<FileId>> {
    let dir = fs::symlink_metadata("/state").ok()?;
    if !dir.is_dir()
        || dir.uid() != 0
        || dir.gid() != 0
        || dir.mode() & 0o7777 != 0o700
        || Path::new("/state/password.next").try_exists().ok()?
    {
        return None;
    }
    [
        PLAN,
        "/etc/passwd",
        LOGIN,
        "/state/identity",
        "/state/password",
        "/state/settings",
        "/etc/nixith/pam-verify/nx-verify",
        "/etc/nixith/pam-verify/other",
    ]
    .into_iter()
    .map(stamp)
    .collect()
}

#[derive(PartialEq, Eq)]
struct Inputs {
    versions: Vec<FileId>,
    plan: Vec<u8>,
    passwd: Vec<u8>,
    name: String,
}

impl Inputs {
    fn read() -> Option<Self> {
        // During temporary recovery the manager can still serve the session,
        // but no fresh challenge or positive result may rely on that profile.
        #[cfg(nx_pair_test)]
        if Path::new("/run/safe-profile").try_exists().ok()? {
            return None;
        }
        let versions = stamps()?;
        let plan = input::read(PLAN, true).ok()?;
        let passwd = input::read("/etc/passwd", true).ok()?;
        let published = input::read(LOGIN, true).ok()?;
        let name = std::str::from_utf8(&published)
            .ok()?
            .strip_suffix('\n')?
            .to_owned();
        if nith_access::accounts(&passwd).ok()?.get(name.as_str()) != Some(&1000)
            || stamps()? != versions
        {
            return None;
        }
        Some(Self {
            versions,
            plan,
            passwd,
            name,
        })
    }
}

struct Token(Box<[u8; 129]>);

impl Drop for Token {
    fn drop(&mut self) {
        // SAFETY: unique live allocation, not moved or copied to another buffer.
        unsafe { sodium_memzero(self.0.as_mut_ptr().cast(), self.0.len()) }
    }
}

fn challenge(socket: &mut UnixStream, name: &str) -> io::Result<i32> {
    let account = CString::new(name).map_err(|_| invalid())?;
    socket.write_all(b"?")?;
    let mut token = Token(Box::new([0; 129]));
    let length = receive(socket, &mut *token.0, wire::ANSWER_LIMIT, true)?;
    if !(10..=128).contains(&length) || token.0[..length].contains(&0) {
        return Ok(0);
    }
    // SAFETY: both buffers outlive this single synchronous conversation.
    let verdict = unsafe { nx_console_login(account.as_ptr(), token.0.as_ptr(), length) };
    drop(token);
    Ok(verdict)
}

fn verify(mut socket: UnixStream) -> io::Result<()> {
    socket.set_write_timeout(Some(Duration::from_secs(2)))?;
    // SAFETY: the connected socket stays live throughout each query.
    if unsafe { nx_peer_uid(socket.as_raw_fd()) } != 1000 {
        return socket.write_all(b"D");
    }
    let mut frame = [0; 5];
    receive(&mut socket, &mut frame, Duration::from_secs(2), false)?;
    let Some(argv) = arguments(frame[4]).filter(|_| frame[..4] == *b"NXV1") else {
        return socket.write_all(b"D");
    };
    let Some(inputs) = Inputs::read() else {
        return socket.write_all(b"D");
    };
    let Ok(policy) = Policy::parse(&inputs.plan, &inputs.passwd) else {
        return socket.write_all(b"D");
    };
    if policy.provider != "doas-rs"
        || policy.len() != 3
        || policy.explain_uid(1000, &argv).verdict != Verdict::Authenticate
        || !paired::healthy()
    {
        return socket.write_all(b"D");
    }
    let mut response = None;
    let decision = policy.authenticate_uid(1000, &argv, |user| {
        if user != inputs.name {
            return false;
        }
        response = Some(challenge(&mut socket, user));
        matches!(response, Some(Ok(1)))
    });
    let outcome = response.ok_or_else(invalid)??;
    let current = Inputs::read();
    // SAFETY: the client's write half may close, the full connection must remain open.
    let live =
        unsafe { nx_peer_open(socket.as_raw_fd()) == 1 && nx_peer_uid(socket.as_raw_fd()) == 1000 };
    let facts = [
        outcome == 1,
        current.is_some(),
        current.as_ref() == Some(&inputs),
        live,
    ];
    if policy::confirm(decision, facts) == Verdict::Allow && paired::healthy() {
        socket.write_all(b"A")
    } else {
        // One single-threaded verifier per test guest. Never cache the answer.
        std::thread::sleep(Duration::from_secs(2));
        socket.write_all(if outcome == -1 { b"B" } else { b"N" })
    }
}

fn serve() -> io::Result<()> {
    context(0)?;
    if std::env::var("UNIT_SV_LISTEN_FD").as_deref() != Ok("4")
        || std::env::var("UNIT_SV_READY_FD").as_deref() != Ok("3")
        || fs::read_link("/proc/1/ns/net")? == fs::read_link("/proc/self/ns/net")?
        // SAFETY: this helper checks the inherited descriptor types and manager.
        || unsafe { nx_managed_fds() } != 1
        || !paired::consistent()
    {
        return Err(invalid());
    }
    // SAFETY: the manager passed fresh, validated descriptors on exec.
    let mut ready = unsafe { UnixStream::from_raw_fd(3) };
    let listener = unsafe { UnixListener::from_raw_fd(4) };
    if listener.local_addr()?.as_pathname() != Some(Path::new(CHANNEL)) {
        return Err(invalid());
    }
    let id = listener_id(true)?;
    chown(CHANNEL, None, Some(1000))?;
    fs::set_permissions(CHANNEL, fs::Permissions::from_mode(0o660))?;
    if listener_id(false)? != id {
        return Err(invalid());
    }
    ready.write_all(b"r")?;
    drop(ready);
    loop {
        let (socket, _) = listener.accept()?;
        if listener_id(false)? != id {
            return Err(invalid());
        }
        // A broken peer cannot retire the service. A disagreement with
        // Rattle always retires it, so restart reruns all 544 comparisons.
        let _ = verify(socket);
        if !paired::healthy() {
            return Err(invalid());
        }
    }
}

fn main() -> ExitCode {
    if std::env::args_os()
        .skip(1)
        .eq([std::ffi::OsStr::new("--serve")])
        && serve().is_ok()
    {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}
