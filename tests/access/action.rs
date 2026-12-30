//! Two fixed messages to PID 1, confined to the separate offline action test.
//! No caller-supplied service names, environment, arguments, or paths.
use super::{input, invalid, layout, peer};
use std::fs;
use std::io::{self, Read, Write};
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::os::unix::net::UnixStream;
use std::path::Path;

const RESULT: &str = "/run/nx-action/result";
const PLAN: &str = "/etc/nixith/services/plan";
const EXPECTED_PLAN: &[u8] = include_bytes!(env!("NX_TEST_UNITS"));
const IDENTITY: &[u8] = include_bytes!(env!("NX_TEST_IDENTITY"));

pub(super) fn ready() -> bool {
    let check = || -> io::Result<bool> {
        let private = fs::symlink_metadata("/run/nx-action")?;
        let socket = fs::symlink_metadata("/run/ninitctl")?;
        if !private.is_dir()
            || private.uid() != 0
            || private.gid() != 0
            || private.mode() & 0o7777 != 0o700
            || !socket.file_type().is_socket()
            || socket.uid() != 0
            || socket.mode() & 0o7777 != 0o600
            || !matches!(fs::symlink_metadata(RESULT), Err(e) if e.kind() == io::ErrorKind::NotFound)
            || fs::read_link("/run/units/.db/ninit")? != Path::new("/etc/nixith/services")
            || !input::read(PLAN, true).is_ok_and(|p| p == EXPECTED_PLAN)
            || !layout::expected_action()
        {
            return Ok(false);
        }
        let file = input::open_input(layout::ACTION)?;
        let mut bytes = vec![];
        file.take(IDENTITY.len() as u64 + 1)
            .read_to_end(&mut bytes)?;
        Ok(bytes == IDENTITY)
    };
    check().unwrap_or(false)
}

enum Step {
    Start,
    Stop,
}

fn transition(step: Step) -> io::Result<()> {
    let mut ctl = UnixStream::connect("/run/ninitctl")?;
    if peer(&ctl)? != 0 {
        return Err(invalid());
    }
    let request: &[u8] = match step {
        Step::Start => b"start 0 0 0 nx-identity\n",
        Step::Stop => b"stop 0 0 0 nx-identity\n",
    };
    ctl.write_all(request)?;
    let mut response = Vec::new();
    ctl.take(5).read_to_end(&mut response)?;
    if response != b"+OK\n" {
        return Err(invalid());
    }
    Ok(())
}

pub(super) fn diagnose() -> io::Result<()> {
    // ninit waits for the oneshot's exit. Successful oneshots stay marked
    // started until stopped. Require a completed stop before replying.
    transition(Step::Start)?;
    transition(Step::Stop)?;
    let meta = fs::symlink_metadata(RESULT)?;
    if meta.uid() != 0 || meta.gid() != 0 || meta.mode() & 0o7777 != 0o600 {
        return Err(invalid());
    }
    let outcome = input::read(RESULT, true).map_err(|_| invalid())?;
    let pid = std::str::from_utf8(&outcome)
        .ok()
        .and_then(|s| {
            s.strip_prefix("uid=0 gid=0 ppid=1 nnp=1 net=private path=/bin fd9=closed pid=")
        })
        .and_then(|s| s.strip_suffix('\n'))
        .and_then(|s| s.parse::<u32>().ok())
        .filter(|&p| p > 1)
        .ok_or_else(invalid)?;
    eprintln!("NX-UNIT stopped pid={pid}");
    Ok(())
}
