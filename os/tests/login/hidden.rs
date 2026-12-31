//! Hidden input for the disposable Workstation verification client only.
//! Read a single byte at a time, never read ahead into the next shell command.
use super::{raw_mode::RawMode, secret::Password, wire::invalid};
use std::ffi::{c_int, c_short, c_void};
use std::io::{self, Write};
use std::net::Shutdown;
use std::os::fd::{AsRawFd, RawFd};
use std::os::unix::net::UnixStream;
use std::time::{Duration, Instant};

const READABLE: c_short = 1;
const MESSAGE: &str = "Request ended. Input discarded. Press Enter to return.";

#[repr(C)]
struct Event {
    fd: c_int,
    events: c_short,
    revents: c_short,
}

unsafe extern "C" {
    fn poll(events: *mut Event, count: usize, timeout_ms: c_int) -> c_int;
    fn read(fd: c_int, data: *mut c_void, size: usize) -> isize;
}

fn key(input: RawFd) -> io::Result<u8> {
    let mut byte = 0u8;
    loop {
        // SAFETY: The writable buffer is exactly one byte.
        match unsafe { read(input, (&mut byte as *mut u8).cast(), 1) } {
            1 => return Ok(byte),
            0 => return Err(io::ErrorKind::UnexpectedEof.into()),
            _ => {
                let error = io::Error::last_os_error();
                if error.kind() != io::ErrorKind::Interrupted {
                    return Err(error);
                }
            }
        }
    }
}

fn next(input: RawFd, peer: RawFd, deadline: Instant) -> io::Result<Option<u8>> {
    let watch = |fd| Event {
        fd,
        events: READABLE,
        revents: 0,
    };
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Ok(None);
        }
        let mut events = [watch(input), watch(peer)];
        let timeout = c_int::try_from(left.as_millis())
            .unwrap_or(c_int::MAX)
            .max(1);
        // SAFETY: The array and both descriptors remain live for this call.
        if unsafe { poll(events.as_mut_ptr(), events.len(), timeout) } < 0 {
            let error = io::Error::last_os_error();
            if error.kind() == io::ErrorKind::Interrupted {
                continue;
            }
            return Err(error);
        }
        // While awaiting an answer there can be no data from the peer. Even
        // a seemingly valid status at this point invalidates the challenge.
        if Instant::now() >= deadline || events[1].revents != 0 {
            return Ok(None);
        }
        if events[0].revents & !READABLE != 0 {
            return Err(invalid());
        }
        if events[0].revents == READABLE {
            return key(input).map(Some);
        }
    }
}

fn collect(
    input: RawFd,
    socket: &mut UnixStream,
    output: &mut impl Write,
    limit: Duration,
) -> io::Result<bool> {
    let deadline = Instant::now() + limit;
    let mut password = Password::empty();
    while let Some(byte) = next(input, socket.as_raw_fd(), deadline)? {
        match byte {
            3 | 4 => return Ok(false), // Ctrl+C or Ctrl+D
            8 | 127 => password.erase(),
            21 => password = Password::empty(), // Ctrl+U
            b'\r' | b'\n' => {
                if !password.filled() {
                    return Ok(false);
                }
                password.validate().map_err(|_| invalid())?;
                if Instant::now() >= deadline {
                    return Err(invalid());
                }
                password.write_to(socket)?;
                return Ok(true);
            }
            _ => password.push(byte),
        }
    }
    // A user could still be typing. Clear the answer, close the connection
    // and swallow the remainder of this line with echo disabled.
    drop(password);
    let _ = socket.shutdown(Shutdown::Both);
    write!(output, "\n{MESSAGE}")?;
    output.flush()?;
    while !matches!(key(input)?, b'\r' | b'\n' | 3 | 4) {}
    Err(invalid())
}

pub(super) fn answer(socket: &mut UnixStream, limit: Duration) -> io::Result<bool> {
    let _input = io::stdin().lock();
    let mut terminal = RawMode::start(true)?;
    let mut output = io::stderr().lock();
    write!(output, "doas-rs test password: ")?;
    output.flush()?;
    let result = collect(0, socket, &mut output, limit);
    // Single-key mode uses TCSAFLUSH so no buffered paste reaches the shell.
    terminal.restore()?;
    writeln!(output)?;
    result
}

#[cfg(test)]
#[path = "hidden_tests.rs"]
mod tests;
