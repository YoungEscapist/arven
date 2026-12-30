//! Test-only interactive frontend for the one-shot verdict in a RAM guest.
//! No executor and no authentication token. Only one fixed action can be queried.
#[path = "../../access/input.rs"]
mod input;
#[path = "../../access/policy.rs"]
mod policy;
#[allow(dead_code)]
#[path = "../../console_install/raw_mode.rs"]
mod raw_mode;
#[allow(dead_code)]
#[path = "../../console_install/secret.rs"]
mod secret;

use policy::{Policy, Verdict};
use std::fs;
use std::io::{self, IsTerminal, Read, Write};
use std::net::Shutdown;
use std::os::fd::AsRawFd;
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::Duration;

const ACTION: &str = "/libexec/nixith/identity";
const SOCKET: &str = "/run/nx-verdict";

unsafe extern "C" {
    fn nx_peer_uid(fd: i32) -> i32;
    fn getuid() -> u32;
    fn geteuid() -> u32;
    fn getgid() -> u32;
    fn getegid() -> u32;
}

fn guest() -> bool {
    let equals = |p, value| fs::read_to_string(p).is_ok_and(|s| s.trim() == value);
    Path::new("/run/nx-auth-test").is_file()
        && equals("/sys/class/dmi/id/product_name", "NixithAccessLab1")
        && equals("/proc/sys/kernel/osrelease", "7.4.0")
        && equals("/proc/1/comm", "ninit")
        && fs::read_to_string("/proc/cmdline")
            .is_ok_and(|s| s.split_whitespace().any(|w| w == "nixith.access-test=1"))
        && fs::read_to_string("/proc/self/status")
            .is_ok_and(|s| s.lines().any(|line| line == "NoNewPrivs:\t1"))
        && [ACTION, "/bin/sudo", "/etc/shadow"]
            .iter()
            .all(|p| matches!(Path::new(p).try_exists(), Ok(false)))
}

fn open() -> io::Result<UnixStream> {
    let parent = fs::symlink_metadata("/run")?;
    let file = fs::symlink_metadata(SOCKET)?;
    if !parent.is_dir()
        || parent.uid() != 0
        || parent.mode() & 0o022 != 0
        || !file.file_type().is_socket()
        || file.uid() != 0
        || file.gid() != 1000
        || file.mode() & 0o7777 != 0o660
        || file.nlink() != 1
    {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    let stream = UnixStream::connect(SOCKET)?;
    // SAFETY: stream owns a connected Unix domain socket throughout the call.
    if unsafe { nx_peer_uid(stream.as_raw_fd()) } != 0 {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    let limit = Some(Duration::from_secs(8));
    stream.set_read_timeout(limit)?;
    stream.set_write_timeout(limit)?;
    Ok(stream)
}

fn terminal() -> io::Result<bool> {
    if !io::stdin().is_terminal() || !io::stderr().is_terminal() {
        return Ok(false);
    }
    let input = fs::metadata("/proc/self/fd/0")?;
    let prompt = fs::metadata("/proc/self/fd/2")?;
    Ok(input.dev() == prompt.dev() && input.ino() == prompt.ino() && input.rdev() == prompt.rdev())
}

fn ask(command: &[String]) -> io::Result<bool> {
    let mut socket = open()?;
    // The exact command is fixed by verify() before any connection or prompt.
    let bytes = command.join("\0");
    socket.write_all(&(bytes.len() as u16).to_be_bytes())?;
    socket.write_all(bytes.as_bytes())?;
    let mut reply = [0];
    socket.read_exact(&mut reply)?;
    let answered = match reply[0] {
        b'?' => {
            let sent = secret::answer_access(&mut socket).unwrap_or(false);
            socket.shutdown(Shutdown::Write)?;
            socket.read_exact(&mut reply)?;
            sent
        }
        b'D' | b'N' => false,
        _ => return Err(io::ErrorKind::InvalidData.into()),
    };
    if socket.read(&mut [0])? != 0 || !matches!(reply[0], b'A' | b'D' | b'N') {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(answered && reply[0] == b'A')
}

fn verify() -> Result<u8, String> {
    // SAFETY: Linux get[eu]id and get[eg]id have no preconditions.
    let (uid, effective, group, egroup) = unsafe { (getuid(), geteuid(), getgid(), getegid()) };
    if uid == 0 || uid != effective || group == 0 || group != egroup {
        return Err("unprivileged test client required".into());
    }
    let args = std::env::args_os()
        .skip(1)
        .map(|w| w.into_string().map_err(|_| "invalid test request"))
        .collect::<Result<Vec<_>, _>>()?;
    let command = match args.as_slice() {
        [op, dash, command @ ..] if op == "verify-self" && dash == "--" && !command.is_empty() => {
            command
        }
        _ => return Err("invalid test request".into()),
    };
    if !guest() {
        return Err("unavailable outside the test guest".into());
    }
    let policy = Policy::parse(
        &input::read("/etc/nixith/access.plan", true)?,
        &input::read("/etc/passwd", true)?,
    )?;
    let preview = policy.explain_uid(uid, command);
    if preview.verdict != Verdict::Authenticate {
        println!("deny: {}", preview.reason);
        return Ok(1);
    }
    if uid != 1000
        || policy.len() != 2
        || command != [ACTION, "--uid"]
        || policy.provider != "doas-rs"
    {
        println!("deny: no matching test request");
        return Ok(1);
    }
    if !matches!(terminal(), Ok(true)) {
        return Err("one terminal required".into());
    }
    match ask(command) {
        Ok(true) => {
            // SAFETY: caller identifiers are read only, there is no session or helper.
            if unsafe { (getuid(), geteuid(), getgid(), getegid()) } != (uid, uid, group, group) {
                return Err("unexpected identity".into());
            }
            println!("verified only: uid={uid} (not executed)");
            Ok(0)
        }
        Ok(false) => {
            println!("deny: not authenticated");
            Ok(1)
        }
        Err(_) => Err("test provider unavailable".into()),
    }
}

fn main() -> std::process::ExitCode {
    match verify() {
        Ok(code) => std::process::ExitCode::from(code),
        Err(error) => {
            eprintln!("deny: {error}");
            std::process::ExitCode::from(2)
        }
    }
}
