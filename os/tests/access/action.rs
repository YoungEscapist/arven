//! Fixed start and stop messages to PID 1 in the offline action test.
//! No caller-supplied service names, environment, arguments, or paths.
use super::record::checkpoint;
use super::unit_snapshot::{Revision, Stage};
use super::{input, invalid, layout};
use std::os::fd::AsRawFd;
use std::time::Duration;

unsafe extern "C" {
    fn nx_system_manager(fd: i32) -> i32;
}
use std::fs;
use std::io::{self, Read, Write};
use std::os::unix::fs::{FileTypeExt, MetadataExt, OpenOptionsExt};
use std::os::unix::net::UnixStream;
use std::path::Path;

const DIRECTORY: &str = "/run/nx-action";
const PENDING: &str = "/run/nx-action/pending";
const RESULT: &str = "/run/nx-action/result";
const PLAN: &str = "/etc/nixith/services/plan";
const EXPECTED_PLAN: &[u8] = include_bytes!(env!("NX_TEST_UNITS"));
const IDENTITY: &[u8] = include_bytes!(env!("NX_TEST_IDENTITY"));

fn exists(path: &str) -> io::Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(m)
            if m.is_file()
                && m.uid() == 0
                && m.gid() == 0
                && m.mode() & 0o7777 == 0o600
                && m.nlink() == 1
                && (path != PENDING || m.len() == 0) =>
        {
            Ok(true)
        }
        Ok(_) => Err(invalid()),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e),
    }
}

// One root controller at a time. The kernel drops the lease on exit.
pub(super) fn acquire() -> io::Result<fs::File> {
    let dir = input::open_input(DIRECTORY)?;
    let private = dir.metadata()?;
    if !private.is_dir()
        || private.uid() != 0
        || private.gid() != 0
        || private.mode() & 0o7777 != 0o700
    {
        return Err(invalid());
    }
    if let Err(e) = dir.try_lock() {
        if matches!(e, fs::TryLockError::WouldBlock) {
            eprintln!("NX-UNIT busy");
        }
        return Err(e.into());
    }
    // A one-shot verifier owns its socket. Only PID 1 can remove the
    // service listener, including across supervised restarts.
    #[cfg(not(access_service))]
    match fs::symlink_metadata(super::PATH) {
        Ok(m)
            if m.file_type().is_socket()
                && m.uid() == 0
                && m.gid() == 1000
                && m.mode() & 0o7777 == 0o660
                && m.nlink() == 1 =>
        {
            fs::remove_file(super::PATH)?;
            eprintln!("NX-UNIT socket retired");
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        _ => return Err(invalid()),
    }
    // A pending marker contains no credential and can only cause a stop.
    // Never infer success or repeat an action whose reply was lost.
    if exists(PENDING)? {
        stop(true)?;
        if exists(RESULT)? {
            fs::remove_file(RESULT)?;
        }
        fs::remove_file(PENDING)?;
        eprintln!("NX-UNIT interrupted request retired");
    }
    Ok(dir)
}

fn files_ready(pending: bool) -> io::Result<bool> {
    let private = fs::symlink_metadata(DIRECTORY)?;
    let socket = fs::symlink_metadata("/run/ninitctl")?;
    if !private.is_dir()
        || private.uid() != 0
        || private.gid() != 0
        || private.mode() & 0o7777 != 0o700
        || !socket.file_type().is_socket()
        || socket.uid() != 0
        || socket.mode() & 0o7777 != 0o600
        || exists(RESULT)?
        || exists(PENDING)? != pending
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
}

pub(super) fn prepare() -> Option<Revision> {
    if files_ready(false).ok()? {
        snapshot(Stage::Idle).ok()
    } else {
        None
    }
}

fn manager() -> io::Result<UnixStream> {
    let ctl = UnixStream::connect("/run/ninitctl")?;
    // SAFETY: the live stream owns the fd for the duration of getsockopt.
    if unsafe { nx_system_manager(ctl.as_raw_fd()) } != 1 {
        return Err(invalid());
    }
    ctl.set_read_timeout(Some(Duration::from_secs(8)))?;
    ctl.set_write_timeout(Some(Duration::from_secs(2)))?;
    Ok(ctl)
}

fn snapshot(stage: Stage) -> io::Result<Revision> {
    let mut ctl = manager()?;
    ctl.write_all(b"snapshot 0 0 0 full\n")?;
    let mut data = Vec::new();
    ctl.take(4097).read_to_end(&mut data)?;
    if data.len() > 4096 {
        return Err(invalid());
    }
    Revision::parse(&data, EXPECTED_PLAN, stage).ok_or_else(invalid)
}

enum Step {
    Start,
    Stop,
    Retire,
}

enum Reply {
    Done,
    Stale,
}

fn transition(step: Step, revision: Revision) -> io::Result<Reply> {
    let mut ctl = manager()?;
    let operation = match step {
        Step::Start => "start 0 0 0 nx-identity",
        Step::Stop => "stop 0 0 0 nx-identity",
        Step::Retire => "stop 0 0 1 nx-identity",
    };
    writeln!(ctl, "if {} {operation}", revision.token())?;
    let mut response = Vec::new();
    ctl.take(32).read_to_end(&mut response)?;
    match response.as_slice() {
        b"+OK\n" => Ok(Reply::Done),
        b"-ERR stale revision\n" => Ok(Reply::Stale),
        _ => Err(invalid()),
    }
}

fn stop(retire: bool) -> io::Result<()> {
    // The start itself invalidates the first revision. Retire only in a
    // freshly verified copy of the exact graph, never a new unit by name.
    let (step, before, after) = if retire {
        (Step::Retire, Stage::Retiring, Stage::Retired)
    } else {
        (Step::Stop, Stage::Stopping, Stage::Idle)
    };
    match transition(step, snapshot(before)?)? {
        Reply::Done => {
            if !retire {
                checkpoint("after-stop")?;
            }
            // Acknowledgement and observation are separate. A missing socket,
            // different graph or unfinished stop must preserve the marker.
            snapshot(after).map(|_| ())
        }
        Reply::Stale => Err(invalid()),
    }
}

pub(super) fn diagnose(
    mut client: UnixStream,
    initial: Revision,
    still_valid: impl FnOnce(&UnixStream) -> bool,
) -> io::Result<()> {
    // Interruptions before a confirmed stop keep the marker. No retry
    // may infer that the client received or acted on a reply.
    fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(PENDING)?;
    checkpoint("before-start")?;
    if !files_ready(true)? || !still_valid(&client) {
        eprintln!("NX-UNIT request withdrawn");
        fs::remove_file(PENDING)?;
        return client.write_all(b"N");
    }
    if let Reply::Stale = transition(Step::Start, initial)? {
        // PID 1 explicitly refused before scheduling. No action to retire.
        eprintln!("NX-UNIT stale revision");
        fs::remove_file(PENDING)?;
        return client.write_all(b"N");
    }
    checkpoint("after-start")?;
    stop(false)?;
    let reply = if report().is_ok() {
        // In the service guest the next connection can arrive immediately.
        // Consume this exact report before publishing the response.
        #[cfg(access_service)]
        fs::remove_file(RESULT)?;
        b"R"
    } else {
        eprintln!("NX-UNIT incomplete");
        b"F"
    };
    let sent = client.write_all(reply);
    #[cfg(not(access_service))]
    sent?;
    #[cfg(access_service)]
    if sent.is_err() {
        // The unit is already down and a valid report was consumed. A
        // departing client must not consume the manager's retry budget.
        // clean() still refuses to proceed with an unexpected report.
        eprintln!("NX-UNIT reply lost after stop");
    }
    fs::remove_file(PENDING)
}

#[cfg(access_service)]
pub(super) fn clean() -> io::Result<()> {
    if exists(RESULT)? || exists(PENDING)? {
        return Err(invalid());
    }
    Ok(())
}

fn report() -> io::Result<()> {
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
