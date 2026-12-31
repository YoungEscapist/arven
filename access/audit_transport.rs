//! The diskless ninit oneshot needs time to report failure before its 15 s startup limit.
use std::ffi::c_int;
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, RawFd};
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const TIMEOUT: Duration = Duration::from_secs(if cfg!(access_review_guest) { 10 } else { 15 });
const RETRY_DELAY: Duration = Duration::from_millis(1);
const CHUNK: usize = 8192;

unsafe extern "C" {
    fn fcntl(fd: c_int, command: c_int, ...) -> c_int;
}

fn nonblocking(fd: RawFd) -> io::Result<()> {
    // Linux UAPI values on x86_64 and aarch64, as in access/input.rs.
    const F_GETFL: c_int = 3;
    const F_SETFL: c_int = 4;
    const O_NONBLOCK: c_int = 1 << 11;
    // SAFETY: The endpoint is owned by the caller and remains open for both calls.
    let flags = unsafe { fcntl(fd, F_GETFL) };
    if flags == -1 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: F_SETFL takes one c_int containing the status flags.
    if unsafe { fcntl(fd, F_SETFL, flags | O_NONBLOCK) } == -1 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

pub(super) fn exchange(program: &Path, input: &[u8], expected: &[u8]) -> io::Result<()> {
    exchange_until(program, input, expected, Instant::now() + TIMEOUT)
}

#[cfg(access_review_guest)]
pub(super) fn exchange_pair(program: &Path, pair: [&super::Batch; 2]) -> io::Result<()> {
    // The diskless guest has a single oneshot deadline for the whole request.
    let deadline = Instant::now() + TIMEOUT;
    for batch in pair {
        exchange_until(
            program,
            batch.input.as_bytes(),
            batch.expected.as_bytes(),
            deadline,
        )?;
    }
    Ok(())
}

fn exchange_until(
    program: &Path,
    input: &[u8],
    expected: &[u8],
    deadline: Instant,
) -> io::Result<()> {
    if !program.is_absolute() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "audit executable path must be absolute",
        ));
    }
    if Instant::now() >= deadline {
        return Err(timed_out());
    }
    let mut child = Command::new(program)
        .env_clear()
        .current_dir("/")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    exchange_child(&mut child, input, expected, deadline)
}

fn exchange_child(
    child: &mut Child,
    input: &[u8],
    expected: &[u8],
    deadline: Instant,
) -> io::Result<()> {
    let result = transfer(child, input, expected, deadline);
    if result.is_err() {
        // transfer has dropped both endpoints. The child may already have exited.
        let _ = child.kill();
        child.wait()?;
    }
    result
}

fn transfer(
    child: &mut Child,
    mut input: &[u8],
    mut expected: &[u8],
    deadline: Instant,
) -> io::Result<()> {
    let (Some(sink), Some(source)) = (child.stdin.take(), child.stdout.take()) else {
        return Err(io::Error::other("missing audit executable pipes"));
    };
    nonblocking(sink.as_raw_fd())?;
    nonblocking(source.as_raw_fd())?;
    let mut sink = Some(sink);
    let mut source = Some(source);
    let mut reply = [0; CHUNK];

    loop {
        if Instant::now() >= deadline {
            return Err(timed_out());
        }
        let mut progress = false;
        if let Some(pipe) = &mut source {
            // Read one byte beyond the expected response to detect surplus output.
            let read_len = expected.len().saturating_add(1).min(reply.len());
            match pipe.read(&mut reply[..read_len]) {
                Ok(0) if expected.is_empty() => {
                    source = None;
                    progress = true;
                }
                Ok(0) => return Err(unexpected_reply()),
                Ok(n) if expected.starts_with(&reply[..n]) => {
                    expected = &expected[n..];
                    progress = true;
                }
                Ok(_) => return Err(unexpected_reply()),
                Err(err) if retryable(&err) => {}
                Err(err) => return Err(err),
            }
        }
        if input.is_empty() {
            sink = None;
        }
        if let Some(pipe) = &mut sink {
            match pipe.write(&input[..input.len().min(CHUNK)]) {
                Ok(0) => {
                    return Err(io::Error::new(
                        io::ErrorKind::WriteZero,
                        "audit executable input write made no progress",
                    ));
                }
                Ok(n) => {
                    input = &input[n..];
                    progress = true;
                }
                Err(err) if retryable(&err) => {}
                Err(err) => return Err(err),
            }
        }
        if source.is_none() && sink.is_none() {
            if let Some(status) = child.try_wait()? {
                if Instant::now() >= deadline {
                    return Err(timed_out());
                }
                if status.success() {
                    return Ok(());
                }
                return Err(io::Error::other(
                    "audit executable returned a failure status",
                ));
            }
        }
        if !progress {
            thread::sleep(RETRY_DELAY.min(deadline.saturating_duration_since(Instant::now())));
        }
    }
}

fn retryable(err: &io::Error) -> bool {
    matches!(
        err.kind(),
        io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
    )
}

fn timed_out() -> io::Error {
    io::Error::new(io::ErrorKind::TimedOut, "audit executable timed out")
}

fn unexpected_reply() -> io::Error {
    io::Error::new(
        io::ErrorKind::InvalidData,
        "unexpected audit executable reply",
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::env;
    use std::path::PathBuf;

    fn executable(name: &str) -> PathBuf {
        let candidate = env::split_paths(&env::var_os("PATH").unwrap())
            .map(|dir| dir.join(name))
            .find(|path| path.is_file())
            .unwrap_or_else(|| panic!("missing test executable {name}"));
        // BusyBox selects the applet using the basename of the symlink.
        std::path::absolute(candidate).unwrap()
    }

    #[test]
    fn shuttles_large_ordered_batch() {
        let input: String = (0..4225)
            .map(|case| format!("{case:04} {}\n", "0".repeat(400)))
            .collect();
        exchange(&executable("cat"), input.as_bytes(), input.as_bytes()).unwrap();
    }

    #[test]
    fn requires_exact_output_and_eof() {
        let cat = executable("cat");
        for (input, expected) in [
            (&b"10\n11\n"[..], &b"11\n10\n"[..]),
            (b"10\n", b"10\n11\n"),
            (b"10\n11\n", b"10\n"),
        ] {
            assert_eq!(
                exchange(&cat, input, expected).unwrap_err().kind(),
                io::ErrorKind::InvalidData
            );
        }
        assert_eq!(
            exchange(&executable("yes"), &[], &[]).unwrap_err().kind(),
            io::ErrorKind::InvalidData
        );
    }

    #[test]
    fn rejects_a_broken_input_pipe() {
        let input = vec![b'0'; 1024 * 1024];
        assert_eq!(
            exchange(&executable("true"), &input, &[])
                .unwrap_err()
                .kind(),
            io::ErrorKind::BrokenPipe
        );
    }

    #[test]
    fn requires_zero_exit_status() {
        assert!(exchange(&executable("false"), &[], &[]).is_err());
    }

    #[test]
    fn launches_with_empty_environment_and_root_directory() {
        exchange(&executable("env"), &[], &[]).unwrap();
        exchange(&executable("pwd"), &[], b"/\n").unwrap();
        assert_eq!(
            exchange(Path::new("cat"), &[], &[]).unwrap_err().kind(),
            io::ErrorKind::InvalidInput
        );
    }

    #[test]
    fn times_out_and_reaps_blocked_child() {
        use std::os::unix::process::ExitStatusExt;

        let mut child = Command::new(executable("sleep"))
            .arg("30")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        let input = vec![b'0'; 1024 * 1024];
        let start = Instant::now();
        assert_eq!(
            exchange_child(
                &mut child,
                &input,
                b"10\n",
                start + Duration::from_millis(50)
            )
            .unwrap_err()
            .kind(),
            io::ErrorKind::TimedOut
        );
        assert!(start.elapsed() < Duration::from_secs(5));
        assert_eq!(child.try_wait().unwrap().unwrap().signal(), Some(9));
    }
}
