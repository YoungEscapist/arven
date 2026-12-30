// Take one consistent view on the single manager thread. The revision is
// local to a running instance, not a credential or a persistent generation.
use super::{endpoint, Credentials, Job, Plan, RestartPolicy, State};
use std::collections::HashMap;
use std::fmt::Write as _;
use std::io::{self, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::UnixStream;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

unsafe extern "C" {
    fn ni_writable(ep: i32, fd: i32) -> i32;
}

pub(super) struct Revision {
    instance: String,
    sequence: u64,
}

impl Revision {
    pub fn new() -> Self {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default();
        Self {
            instance: format!("{:x}-{:x}", std::process::id(), stamp.as_nanos()),
            sequence: 0,
        }
    }

    pub fn bump(&mut self) {
        self.sequence = self.sequence.wrapping_add(1);
    }

    pub fn token(&self) -> String {
        format!("{}-{:x}", self.instance, self.sequence)
    }
}

impl Job {
    fn phase(&self) -> &'static str {
        match self.state {
            State::Up => "up",
            State::Down => "down",
            State::Starting => "starting",
            State::Stopping => "stopping",
            State::Waiting => "waiting",
        }
    }
}

impl Plan {
    fn edges(&self, job: &Job) -> String {
        let mut result = String::new();
        for &(kind, index) in &job.deps {
            if !result.is_empty() {
                result.push(' ');
            }
            result.push(kind as char);
            result.push_str(&self.jobs[index].name);
        }
        result
    }

    // Only the compiler requests these command vectors. Do not retain a
    // second in-memory copy of the complete plan during normal operation.
    fn append_definition(&self, text: &mut String) {
        let v5 = self.jobs.iter().any(|j| j.isolation.workload.is_some());
        let v4 = self
            .jobs
            .iter()
            .any(|job| job.isolation.requested() || job.listen.is_some());
        let credentials = v4 || self.jobs.iter().any(|job| job.credentials.is_some());
        let extended = credentials || self.jobs.iter().any(|job| job.retry.is_some());
        text.push_str(if v5 {
            "ninit-5\n"
        } else if v4 {
            "ninit-4\n"
        } else if credentials {
            "ninit-3\n"
        } else if extended {
            "ninit-2\n"
        } else {
            "ninit-1\n"
        });
        for j in &self.jobs {
            write!(
                text,
                "{}\0{}\0{}\0{}\0{}\0{}\0{}\0{}\0{}\0{}\0{}",
                j.name,
                j.rank,
                j.kind,
                u8::from(j.notify),
                j.cwd,
                j.log,
                j.start_ms,
                self.edges(j),
                j.stop_ms,
                j.up.len(),
                j.down.len()
            )
            .unwrap();
            if extended {
                for n in RestartPolicy::fields(j.policy()) {
                    write!(text, "\0{n}").unwrap();
                }
            }
            if credentials {
                Credentials::append(text, j.credentials.as_deref());
            }
            if v4 {
                j.isolation.append(text);
                endpoint::append(text, j.listen.as_deref());
            }
            if v5 {
                j.isolation.append_workload(text);
            }
            for arg in j.up.iter().chain(&j.down).chain(&j.logger) {
                text.push('\0');
                text.push_str(arg);
            }
            text.push('\n');
        }
    }

    pub fn snapshot(&self, mode: &str, full: bool) -> String {
        let mut result = format!(
            "ninit-snapshot-1\t{}\t{}\t{}\n",
            self.revision.token(),
            mode,
            self.jobs.len()
        );
        for j in &self.jobs {
            let held = match j.hold {
                Some(h) if h.up => "up",
                Some(_) => "down",
                // A fresh deferred manager has no boot demand. Represent
                // that to planners as a down hold, also across activation.
                // Only starting boot consumes the deferral. No timer or
                // operator hold is created or overwritten.
                None if self.defer_boot && j.name == "boot" => "down",
                None => "-",
            };
            writeln!(
                result,
                "{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}",
                j.name,
                j.phase(),
                j.run.pid,
                u8::from(j.run.failed),
                u8::from(j.run.restart),
                j.kind,
                j.rank,
                held,
                self.edges(j)
            )
            .unwrap();
        }
        if full {
            self.append_definition(&mut result);
        }
        result.push_str("+OK\n");
        result
    }
}

// A large graph need not fit in the kernel send buffer. Retain the immutable
// remainder on EAGAIN, bound its lifetime and never wait for the reader.
const MAX_QUEUED: usize = 16 * 1024 * 1024;

struct Output {
    stream: UnixStream,
    data: String,
    sent: usize,
    since: Instant,
}

impl Output {
    fn flush(&mut self) -> bool {
        while self.sent < self.data.len() {
            match self.stream.write(&self.data.as_bytes()[self.sent..]) {
                Ok(0) => return true,
                Ok(n) => self.sent += n,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => return false,
                Err(_) => return true,
            }
        }
        true
    }
}

#[derive(Default)]
pub(super) struct Outputs(HashMap<i32, Output>);

impl Outputs {
    pub fn send(&mut self, ep: i32, stream: UnixStream, data: String) {
        let queued: usize = self.0.values().map(|o| o.data.len()).sum();
        if data.len() > MAX_QUEUED.saturating_sub(queued) {
            super::reply(stream, "-ERR snapshot backlog full\n");
            return;
        }
        let fd = stream.as_raw_fd();
        let mut output = Output {
            stream,
            data,
            sent: 0,
            since: Instant::now(),
        };
        if !output.flush() && unsafe { ni_writable(ep, fd) } == 0 {
            self.0.insert(fd, output);
        }
    }

    pub fn writable(&mut self, fd: i32) -> bool {
        let Some(output) = self.0.get_mut(&fd) else {
            return false;
        };
        if output.flush() {
            self.0.remove(&fd);
        }
        true
    }

    pub fn expire(&mut self) {
        self.0
            .retain(|_, o| o.since.elapsed() < Duration::from_secs(5));
    }

    pub fn len(&self) -> usize {
        self.0.len()
    }
}
