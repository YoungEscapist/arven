// NixithOS ninit. Plan validation, dependency transactions and child ownership
// live here. Nith process retries are opt-in. Wrapped jobs keep their external policy.
mod activation;
mod credentials;
mod endpoint;
mod holds;
mod isolation;
mod journal;
mod limits;
mod observe;
mod query;
mod restart;
mod retry;
mod sandbox;
mod state;
mod switch;
mod user;
use credentials::Credentials;
use isolation::Isolation;
use restart::RestartPolicy;
use retry::Retry;
use std::collections::{HashMap, HashSet};
use std::env;
use std::ffi::{c_char, CString};
use std::fs::{self, Permissions};
use std::io::{self, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixListener, UnixStream};
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{self, Command, Stdio};
use std::time::{Duration, Instant};

unsafe extern "C" {
    fn ni_signals() -> i32;
    fn ni_signal(fd: i32) -> i32;
    fn ni_child(notify: i32, listener: i32) -> i32;
    fn ni_identity(
        uid: u32,
        gid: u32,
        ngroups: usize,
        groups: *const u32,
        cwd: *const c_char,
    ) -> i32;
    fn ni_reap(ok: *mut i32) -> i32;
    fn ni_epoll() -> i32;
    fn ni_add(ep: i32, fd: i32) -> i32;
    fn ni_next(ep: i32, timeout: i32) -> i32;
    fn ni_power(mode: i32) -> i32;
    fn kill(pid: i32, sig: i32) -> i32;
}
type Result<T> = std::result::Result<T, String>;
fn err(e: impl std::fmt::Display) -> String {
    e.to_string()
}
fn checked(n: i32) -> Result<i32> {
    if n < 0 {
        Err(err(io::Error::last_os_error()))
    } else {
        Ok(n)
    }
}
fn signal(pid: i32, sig: i32) {
    // Only signal children whose exit has not been consumed by waitpid.
    if pid > 1 {
        unsafe {
            kill(pid, sig);
        }
    }
}
fn deadline(ms: u64) -> Option<Instant> {
    if ms == 0 {
        None
    } else {
        Instant::now().checked_add(Duration::from_millis(ms))
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum State {
    Down,
    Waiting,
    Starting,
    Up,
    Stopping,
}
use State::*;

#[derive(Default)]
struct Running {
    pid: i32,
    group: Option<Box<limits::Group>>,
    logger: i32,
    ready: Option<UnixStream>,
    until: Option<Instant>,
    restart: bool,
    failed: bool,
    timed_out: bool,
    stop_command: bool,
    requested_stop: bool,
}
struct Job {
    name: String,
    rank: u32,
    kind: String,
    notify: bool,
    cwd: String,
    credentials: Option<Box<Credentials>>,
    isolation: Isolation,
    log: String,
    listen: Option<String>,
    bound: Option<Box<activation::Bound>>,
    start_ms: u64,
    stop_ms: u64,
    deps: Vec<(u8, usize)>,
    up: Vec<String>,
    down: Vec<String>,
    logger: Vec<String>,
    state: State,
    run: Running,
    hold: Option<holds::Hold>,
    retry: Option<Box<Retry>>,
}
struct Plan {
    jobs: Vec<Job>,
    ids: HashMap<String, usize>,
    dispatch: Vec<u8>,
    revision: observe::Revision,
    defer_boot: bool,
}
impl Plan {
    fn read(path: &Path) -> Result<Self> {
        let data = fs::read_to_string(path.join("plan")).map_err(err)?;
        let mut lines = data.lines();
        let fixed = match lines.next() {
            Some("ninit-1") => 11,
            Some("ninit-2") => 14,
            Some("ninit-3") => 18,
            Some("ninit-4") => 22,
            Some("ninit-5") => 23,
            _ => return Err("unsupported ninit plan".into()),
        };
        let mut jobs: Vec<Job> = Vec::new();
        let mut ids: HashMap<String, usize> = HashMap::new();
        for line in lines {
            let f: Vec<_> = line.split('\0').collect();
            if f.len() < fixed
                || f[0].is_empty()
                || f[0].contains(char::is_whitespace)
                || !matches!(f[2], "process" | "scripted" | "internal" | "target")
                || !matches!(f[3], "0" | "1")
            {
                return Err("malformed record".into());
            }
            let (credentials, first) = if fixed >= 18 {
                credentials::check_cwd(f[4])?;
                Credentials::read(&f)?
            } else {
                (None, fixed)
            };
            let (isolation, first) = if fixed >= 22 {
                Isolation::read(&f, first)?
            } else {
                (Isolation::default(), first)
            };
            let (listen, first) = if fixed >= 22 {
                endpoint::read(&f, first)?
            } else {
                (None, first)
            };
            let (isolation, first) = if fixed == 23 {
                isolation.read_workload(&f, first)?
            } else {
                (isolation, first)
            };
            let rank: u32 = f[1].parse().map_err(err)?;
            let mut deps = vec![];
            for edge in f[7].split_whitespace() {
                let kind = edge.as_bytes()[0];
                if !matches!(kind, b'+' | b'?' | b'>') {
                    return Err("invalid dependency".into());
                }
                let id = *ids
                    .get(&edge[1..])
                    .ok_or_else(|| format!("missing or unordered {edge}"))?;
                if jobs[id].rank >= rank {
                    return Err("invalid ordering".into());
                }
                deps.push((kind, id));
            }
            let up: usize = f[9].parse().map_err(err)?;
            let down: usize = f[10].parse().map_err(err)?;
            let retry = if fixed >= 14 && f[11..14] != ["0", "0", "0"] {
                let policy = RestartPolicy {
                    delay_ms: f[11].parse().map_err(err)?,
                    limit: f[12].parse().map_err(err)?,
                    window_ms: f[13].parse().map_err(err)?,
                };
                if f[2] != "process" || !policy.valid() {
                    return Err("invalid restart policy".into());
                }
                Some(Box::new(Retry::new(policy)))
            } else {
                None
            };
            if up > f.len() - first
                || down > f.len() - first - up
                || (f[2] != "internal" && up == 0)
            {
                return Err("invalid command".into());
            }
            let argv = |s: &[&str]| s.iter().map(|w| w.to_string()).collect();
            let job = Job {
                name: f[0].into(),
                rank,
                kind: f[2].into(),
                notify: f[3] == "1",
                cwd: f[4].into(),
                credentials: credentials.map(Box::new),
                isolation,
                log: f[5].into(),
                listen,
                bound: None,
                start_ms: f[6].parse().map_err(err)?,
                deps,
                stop_ms: f[8].parse().map_err(err)?,
                up: argv(&f[first..first + up]),
                down: argv(&f[first + up..first + up + down]),
                logger: argv(&f[first + up + down..]),
                retry,
                state: Down,
                run: Running::default(),
                hold: None,
            };
            // v3 and later are standalone Nith graphs. Stray group or environment
            // fields must never be treated as a privileged logger command.
            if fixed >= 18
                && (!job.logger.is_empty()
                    || (job.listen.is_some() && job.kind != "process")
                    || (!job.log.is_empty() && job.kind == "internal")
                    || job.kind == "target"
                    || (job.kind == "internal"
                        && (job.credentials.is_some()
                            || job.isolation.requested()
                            || job.cwd != "/"
                            || up != 0))
                    || (job.kind != "scripted" && down != 0)
                    || (job.kind != "process" && job.notify)
                    || job
                        .up
                        .first()
                        .into_iter()
                        .chain(job.down.first())
                        .any(|prog| !Path::new(prog).is_absolute()))
            {
                return Err("invalid standalone Nith command or credentials".into());
            }
            if job.logger.first().is_some_and(|s| s == "@shared") && job.logger.len() != 5 {
                return Err("invalid journal arguments".into());
            }
            if job.kind == "target"
                && (job.up.len() != 2 || !job.up[0].ends_with(".target") || job.up[0].contains('/'))
            {
                return Err("invalid target".into());
            }
            if ids.insert(job.name.clone(), jobs.len()).is_some() {
                return Err("duplicate job".into());
            }
            jobs.push(job);
        }
        if fixed == 23 && !jobs.iter().any(|j| j.isolation.workload.is_some()) {
            return Err("ninit-5 requires an explicit workload".into());
        }
        if fixed == 22
            && !jobs
                .iter()
                .any(|j| j.isolation.requested() || j.listen.is_some())
        {
            return Err("ninit-4 requires isolation, limits or a listening socket".into());
        }
        endpoint::validate(jobs.iter().map(|j| {
            (
                j.name.as_str(),
                j.listen.as_deref(),
                (!j.log.is_empty()).then_some(j.log.as_str()),
            )
        }))?;
        if fixed == 18 && !jobs.iter().any(|j| j.credentials.is_some()) {
            return Err("ninit-3 requires explicit credentials or env".into());
        }
        if fixed == 14 && !jobs.iter().any(|j| j.retry.is_some()) {
            return Err("ninit-2 requires a restart policy".into());
        }
        let dispatch = fs::read(path.join("dispatch")).map_err(err)?;
        if dispatch != b"00001202" || !ids.contains_key("boot") {
            return Err("invalid dispatch table or no boot job".into());
        }
        Ok(Self {
            jobs,
            ids,
            dispatch,
            revision: observe::Revision::new(),
            defer_boot: false,
        })
    }
    fn reload(&mut self, path: &Path) -> Result<()> {
        let next = Self::read(path)?;
        self.validate_reload(&next)?;
        self.adopt(next);
        Ok(())
    }
    fn validate_reload(&self, next: &Self) -> Result<()> {
        next.check_manager()?;
        for j in &self.jobs {
            if j.state == Down && !j.run.restart && j.hold.is_none() {
                continue;
            }
            let Some(&id) = next.ids.get(&j.name) else {
                return Err(format!("stop {} before removal", j.name));
            };
            if let Some(bound) = &j.bound {
                bound.descriptor().map_err(|e| format!("{}: {e}", j.name))?;
            }
            if (j.state != Down || j.run.restart)
                && (next.jobs[id].listen != j.listen || next.jobs[id].log != j.log)
            {
                return Err(format!(
                    "stop {} before changing its listen or log path",
                    j.name
                ));
            }
            if j.retry_due().is_some() && next.jobs[id].policy() != j.policy() {
                return Err(format!(
                    "stop {} before changing its pending restart policy",
                    j.name
                ));
            }
            if (j.state != Down || j.run.restart)
                && (next.jobs[id].credentials != j.credentials
                    || next.jobs[id].isolation != j.isolation
                    || next.jobs[id].cwd != j.cwd)
            {
                return Err(format!(
                    "stop {} before changing its execution context",
                    j.name
                ));
            }
            if next.jobs[id].kind != j.kind {
                return Err(format!("stop {} before changing type", j.name));
            }
        }
        Ok(())
    }
    fn adopt(&mut self, mut next: Self) {
        for j in &mut self.jobs {
            if let Some(&i) = next.ids.get(&j.name) {
                next.jobs[i].state = j.state;
                next.jobs[i].hold = j.hold;
                if next.jobs[i].listen == j.listen {
                    next.jobs[i].bound = j.bound.take();
                }
                if next.jobs[i].policy() == j.policy() {
                    next.jobs[i].retry = j.retry.take();
                }
                next.jobs[i].run = std::mem::take(&mut j.run);
            }
        }
        next.defer_boot = self.defer_boot;
        std::mem::swap(&mut self.revision, &mut next.revision);
        next.revision.bump();
        *self = next;
    }
    fn start(&mut self, id: usize) {
        self.start_jobs(id, true);
    }
    fn start_jobs(&mut self, id: usize, pull_in: bool) {
        self.revision.bump();
        let mut stack = vec![id];
        while let Some(i) = stack.pop() {
            let j = &mut self.jobs[i];
            if j.hold.is_some_and(|h| !h.up) {
                continue;
            }
            if j.state == Stopping {
                j.run.restart = true;
                continue;
            }
            if j.state != Down || j.run.restart {
                continue;
            }
            if self.defer_boot && j.name == "boot" {
                self.defer_boot = false;
            }
            j.state = Waiting;
            j.run.failed = false;
            for &(k, d) in &j.deps {
                if pull_in && k != b'>' {
                    stack.push(d);
                }
            }
        }
    }
    fn stop(&mut self, id: usize, restart: bool) {
        self.revision.bump();
        let mut set = HashSet::from([id]);
        for (i, j) in self.jobs.iter().enumerate() {
            if (j.state != Down || j.run.restart)
                && j.deps.iter().any(|(k, d)| *k == b'+' && set.contains(d))
            {
                set.insert(i);
            }
        }
        for i in set {
            let j = &mut self.jobs[i];
            j.cancel_retry();
            j.run.restart = restart;
            if j.state == Waiting {
                j.state = Down;
            }
            if j.state == Down && !restart {
                j.bound = None;
            }
            if matches!(j.state, Up | Starting) {
                j.state = Stopping;
                j.run.ready = None;
                j.run.until = None;
            }
        }
    }
}
fn spawn(cmd: &mut Command, ready: i32, listen: i32) -> io::Result<i32> {
    if ready < 0 {
        cmd.env_remove("UNIT_SV_READY_FD");
    } else {
        cmd.env("UNIT_SV_READY_FD", "3");
    }
    if listen < 0 {
        cmd.env_remove("UNIT_SV_LISTEN_FD");
    } else {
        cmd.env("UNIT_SV_LISTEN_FD", "4");
    }
    // The pre-exec hook contains only async-signal-safe syscalls.
    unsafe {
        cmd.pre_exec(move || {
            if ni_child(ready, listen) < 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(())
        });
    }
    Ok(cmd.spawn()?.id() as i32)
}

impl Job {
    fn policy(&self) -> Option<RestartPolicy> {
        self.retry.as_ref().map(|r| r.policy)
    }
    fn retry_due(&self) -> Option<Instant> {
        self.retry.as_ref().and_then(|r| r.due)
    }
    fn cancel_retry(&mut self) {
        if let Some(retry) = &mut self.retry {
            if retry.due.take().is_some() {
                self.run.failed = false;
            }
        }
        // An operator stop takes precedence even while readiness failure
        // is already terminating the previous process.
        self.run.requested_stop = true;
    }
    fn launch(&mut self, ep: i32, down: bool) -> io::Result<()> {
        let words = if down { &self.down } else { &self.up };
        let mut cmd = Command::new(&words[0]);
        cmd.args(&words[1..]).stdin(Stdio::null());
        limits::prepare(&mut cmd, self.isolation, &mut self.run.group)?;
        if let Some(settings) = &self.credentials {
            cmd.env_clear();
            for entry in &settings.env {
                // Both paths through Plan::read have validated every pair.
                if let Some((key, value)) = entry.split_once('=') {
                    cmd.env(key, value);
                }
            }
        }
        if let Some(identity) = self.credentials.as_ref().and_then(|s| s.identity.as_ref()) {
            // Prepare memory before fork. Use chdir with the service's own
            // permissions, never a privileged current_dir set before pre_exec.
            let user = identity.clone();
            let cwd = CString::new(self.cwd.as_str())?;
            unsafe {
                cmd.pre_exec(move || {
                    if ni_identity(
                        user.uid,
                        user.gid,
                        user.groups.len(),
                        user.groups.as_ptr(),
                        cwd.as_ptr(),
                    ) < 0
                    {
                        return Err(io::Error::last_os_error());
                    }
                    Ok(())
                });
            }
        } else {
            cmd.current_dir(&self.cwd);
        }
        let listen = match (down, &self.listen) {
            (false, Some(path)) => {
                if self.bound.is_none() {
                    self.bound = Some(Box::new(activation::Bound::bind(path)?));
                }
                self.bound.as_ref().unwrap().descriptor()?
            }
            _ => -1,
        };
        let shared = !down && self.logger.first().is_some_and(|s| s == "@shared");
        let logger = if shared {
            &self.logger[1..]
        } else {
            &self.logger[..]
        };
        let pipe = if shared {
            journal::connect(&logger[2]).ok()
        } else {
            None
        };
        if let Some(fd) = pipe {
            cmd.stdout(fd.try_clone()?).stderr(fd);
        } else if !down && !logger.is_empty() {
            let (r, w) = io::pipe()?;
            let mut sink = Command::new(&logger[0]);
            sink.args(&logger[1..]).stdin(r);
            cmd.stdout(w.try_clone()?).stderr(w);
            self.run.logger = spawn(&mut sink, -1, -1)?;
        } else if !self.log.is_empty() {
            let file = activation::log(&self.log)?;
            cmd.stdout(file.try_clone()?).stderr(file);
        }
        let mut writer = None;
        if !down && self.notify {
            let (r, w) = UnixStream::pair()?;
            r.set_nonblocking(true)?;
            if unsafe { ni_add(ep, r.as_raw_fd()) } < 0 {
                return Err(io::Error::last_os_error());
            }
            self.run.ready = Some(r);
            writer = Some(w);
        }
        self.run.stop_command = down;
        self.run.pid = spawn(
            &mut cmd,
            writer.as_ref().map_or(-1, AsRawFd::as_raw_fd),
            listen,
        )?;
        self.run.until = deadline(if down { self.stop_ms } else { self.start_ms });
        if !down {
            self.run.requested_stop = false;
            if let Some(retry) = &mut self.retry {
                retry.launched();
            }
            self.state = Starting;
            if self.kind == "process" && !self.notify {
                self.mark_up();
            }
        }
        Ok(())
    }
    fn mark_up(&mut self) {
        self.run.ready = None;
        self.run.until = None;
        self.state = Up;
    }
    fn finish(&mut self, mut failed: bool) {
        if let Some(group) = &mut self.run.group {
            match group.retire() {
                Ok(true) => (),
                Ok(false) => {
                    self.run.failed = failed;
                    self.run.ready = None;
                    self.run.until = deadline(10);
                    self.state = Stopping;
                    return;
                }
                Err(e) => {
                    eprintln!("ninit: {}: cgroup cleanup: {e}", self.name);
                    self.run.restart = false;
                    failed = true;
                }
            }
            self.run.group = None;
        }
        // s6-log owns the log directory lock until it has drained the pipe.
        // Do not acknowledge stop or launch a replacement while it holds it.
        if self.run.logger > 0 {
            self.run.failed = failed;
            self.run.ready = None;
            self.run.until = deadline(3000);
            self.state = Stopping;
            return;
        }
        // Never start a replacement over a failed cleanup.
        let restart = self.run.restart && !(self.run.stop_command && failed);
        if !restart {
            self.bound = None;
            if let Some(retry) = &mut self.retry {
                retry.due = None;
            }
        }
        self.run = Running {
            failed,
            restart,
            ..Running::default()
        };
        self.state = Down;
    }
    fn terminate(&mut self) {
        self.run.ready = None;
        self.state = Stopping;
        if self.run.pid > 0 {
            signal(self.run.pid, 15);
            self.run.until = deadline(if self.stop_ms == 0 {
                90000
            } else {
                self.stop_ms
            });
        } else if self.down.is_empty() {
            self.finish(false);
        }
        // Scripted stop commands are launched by the scheduler.
    }
}

impl Plan {
    fn schedule(&mut self, ep: i32) {
        // Stable reverse order for shutdown. Only dependents being stopped
        // block their predecessors. Independent stops can progress together.
        let mut blocked = HashSet::new();
        for i in (0..self.jobs.len()).rev() {
            let j = &mut self.jobs[i];
            if j.state != Stopping {
                continue;
            }
            if !blocked.contains(&i) && j.run.until.is_none() {
                if j.run.pid == 0 && !j.down.is_empty() {
                    if let Err(e) = j.launch(ep, true) {
                        eprintln!("ninit: stop {}: {e}", j.name);
                        j.finish(true);
                    } else if j.run.until.is_none() {
                        j.run.until = deadline(90000);
                    }
                } else {
                    j.terminate();
                }
            }
            if j.state == Stopping {
                blocked.extend(j.deps.iter().map(|(_, d)| *d));
            }
        }
        let now = Instant::now();
        let restart: Vec<_> = self
            .jobs
            .iter()
            .enumerate()
            .filter(|(_, j)| {
                j.state == Down && j.run.restart && j.retry_due().is_none_or(|due| now >= due)
            })
            .map(|(i, _)| i)
            .collect();
        for i in restart {
            self.jobs[i].run.restart = false;
            self.start(i);
        }
        for i in 0..self.jobs.len() {
            if self.jobs[i].state != Waiting {
                continue;
            }
            let mut failed = false;
            let mut pending = false;
            for &(kind, id) in &self.jobs[i].deps {
                let j = &self.jobs[id];
                pending |= matches!(j.state, Starting | Waiting | Stopping) || j.run.restart;
                failed |= kind == b'+' && j.state == Down && !j.run.restart;
            }
            let j = &mut self.jobs[i];
            match self.dispatch[4 + 2 * (pending as usize) + failed as usize] {
                b'2' => {
                    eprintln!("ninit: {}: required dependency failed", j.name);
                    j.finish(true);
                }
                b'1' if j.kind == "internal" => j.mark_up(),
                b'1' if j.kind == "target" => {
                    if let Err(e) = journal::target(&j.up[0], &j.up[1]) {
                        eprintln!("ninit: cannot journal {}: {e}", j.name);
                    }
                    j.mark_up();
                }
                b'1' => {
                    if let Err(e) = j.launch(ep, false) {
                        eprintln!("ninit: {}: {e}", j.name);
                        j.finish(true);
                    }
                }
                _ => {}
            }
        }
    }
    fn reap(&mut self) {
        let mut success = 0;
        loop {
            let pid = unsafe { ni_reap(&mut success) };
            if pid <= 0 {
                break;
            }
            for j in &mut self.jobs {
                if j.run.logger == pid {
                    self.revision.bump();
                    j.run.logger = 0;
                    if j.state == Stopping && j.run.pid == 0 {
                        j.finish(j.run.failed);
                    } else if matches!(j.state, Up | Starting) {
                        eprintln!("ninit: {} lost its logger", j.name);
                        // A broken logging command must not cause a fork loop.
                        j.run.timed_out = true;
                        j.terminate();
                    }
                    break;
                }
                if j.run.pid != pid {
                    continue;
                }
                self.revision.bump();
                j.run.pid = 0;
                if j.state == Starting && j.kind == "scripted" && success != 0 && !j.run.timed_out {
                    j.mark_up();
                } else {
                    // A long-running process normally exits on SIGTERM, but
                    // a scripted cleanup is a command that must succeed.
                    let clean_exit = j.state == Up && j.retry.is_some() && success != 0;
                    let failed = (j.state != Stopping && !clean_exit)
                        || j.run.timed_out
                        || (j.run.stop_command && success == 0);
                    if failed {
                        eprintln!("ninit: {} failed", j.name);
                        if !j.run.requested_stop && !j.run.restart {
                            if let Some(retry) = &mut j.retry {
                                j.run.restart = retry.request(Instant::now());
                                if !j.run.restart {
                                    eprintln!("ninit: {} restart limit reached", j.name);
                                }
                            }
                        }
                    }
                    j.finish(failed);
                }
                break;
            }
        }
    }
    fn notify(&mut self, fd: i32) {
        for j in &mut self.jobs {
            if let Some(r) = &mut j.run.ready {
                if r.as_raw_fd() != fd {
                    continue;
                }
                self.revision.bump();
                let mut buf = [0; 128];
                match r.read(&mut buf) {
                    Ok(n) if n > 0 => j.mark_up(),
                    Err(e) if e.kind() == io::ErrorKind::WouldBlock => (),
                    _ => {
                        j.run.timed_out = true;
                        j.terminate();
                    }
                }
                break;
            }
        }
    }
    fn timeout(&mut self) -> i32 {
        let mut delay = None;
        for j in &mut self.jobs {
            // Do not block epoll indefinitely while waiting for a retry.
            // A draining logger already has a separate kill deadline.
            if j.state == Down && j.run.restart {
                if let Some(t) = j.retry_due() {
                    let ms = (t.saturating_duration_since(Instant::now()).as_millis() + 1)
                        .min(i32::MAX as u128) as i32;
                    delay = Some(delay.map_or(ms, |d: i32| d.min(ms)));
                }
            }
            if let Some(t) = j.run.until {
                if Instant::now() >= t {
                    self.revision.bump();
                    if j.run.group.as_ref().is_some_and(|g| g.draining()) {
                        j.finish(j.run.failed);
                        delay = Some(0);
                        continue;
                    }
                    if j.run.pid == 0 && j.run.logger > 0 {
                        signal(j.run.logger, 9);
                    } else if j.run.timed_out || j.state == Stopping {
                        signal(j.run.pid, 9);
                    } else {
                        signal(j.run.pid, 2);
                    }
                    j.run.ready = None;
                    j.run.timed_out = true;
                    j.run.until = deadline(if j.stop_ms == 0 { 10000 } else { j.stop_ms });
                }
                // Clamp long waits without turning them into infinite waits.
                let ms = (t.saturating_duration_since(Instant::now()).as_millis() + 1)
                    .min(i32::MAX as u128) as i32;
                delay = Some(delay.map_or(ms, |d: i32| d.min(ms)));
            }
        }
        delay.unwrap_or(-1)
    }
    fn summary(&self) -> String {
        let mut s = String::new();
        for j in &self.jobs {
            s.push_str(match j.state {
                Up => "[{+}     ] ",
                Starting | Waiting => "[{ }<<   ] ",
                Stopping => "[{ }  >> ] ",
                Down => "[     {-}] ",
            });
            s.push_str(&j.name);
            s.push('\n');
        }
        s
    }
}

struct Pending {
    name: String,
    start: bool,
    client: UnixStream,
}
fn reply(mut client: UnixStream, text: &str) {
    // A disconnected controller must never block PID 1.
    let _ = client.write_all(text.as_bytes());
}
fn request(
    plan: &mut Plan,
    path: &Path,
    line: &str,
    clients: &mut Vec<Pending>,
    client: UnixStream,
    shutdown: &mut i32,
    sandbox: Option<&Path>,
    user_session: bool,
) {
    let mut args = line.split_whitespace();
    let mut op = args.next().unwrap_or("");
    let guarded = op == "if";
    if guarded {
        if args.next() != Some(plan.revision.token().as_str()) {
            return reply(client, "-ERR stale revision\n");
        }
        op = args.next().unwrap_or("");
        if !matches!(
            op,
            "start" | "stop" | "restart" | "rescan" | "activate" | "start-one" | "cgroup-check"
        ) {
            return reply(client, "-ERR invalid conditional operation\n");
        }
    }
    let nowait = args.next() == Some("1");
    let _force = args.next();
    let ignore = args.next() == Some("1");
    let name = args.next().unwrap_or("");
    match op {
        "list" => return reply(client, &(plan.summary() + "+OK\n")),
        "cgroup-check" if process::id() != 1 => {
            return reply(client, &format!("-ERR {}\n", limits::REQUIRES_PID1));
        }
        "cgroup-check" => return reply(client, "+OK\n"),
        "activate" | "start-one" if !guarded || sandbox.is_none() => {
            return reply(client, "-ERR requires guarded sandbox request\n");
        }
        "activate" => {
            return match plan.activate(sandbox.unwrap(), name) {
                Ok(()) => reply(client, "+OK\n"),
                Err(e) => reply(client, &format!("-ERR {e}\n")),
            }
        }
        "rescan" if user_session && sandbox.is_none() => {
            return reply(client, "-ERR restart the user manager to reload its plan\n")
        }
        "shutdown" if user_session => {
            *shutdown = 1;
            return reply(client, "+OK\n");
        }
        "poweroff" | "reboot" | "halt" if user_session => {
            return reply(client, "-ERR user sessions support shutdown only\n");
        }
        "rescan" if sandbox.is_some() => return reply(client, "-ERR use nith apply\n"),
        "rescan" => {
            return match plan.reload(path) {
                Ok(()) => reply(client, "+OK\n"),
                Err(e) => reply(client, &format!("-ERR {e}\n")),
            }
        }
        "poweroff" | "reboot" | "halt" => {
            *shutdown = match op {
                "reboot" => 2,
                "halt" => 3,
                _ => 1,
            };
            return reply(client, "+OK\n");
        }
        _ => {}
    }
    let Some(&id) = plan.ids.get(name) else {
        return reply(
            client,
            if ignore && op == "stop" {
                "+OK\n"
            } else {
                "-ERR unknown service\n"
            },
        );
    };
    let j = &plan.jobs[id];
    match op {
        "status" => {
            let state = match j.state {
                Waiting | Starting => "starting",
                Up => "started",
                Stopping => "stopping",
                Down => "stopped",
            };
            let why = if j.state == Down && j.retry_due().is_some() {
                "    Stopped because: failed\n    Automatic restart pending\n"
            } else if j.run.failed {
                "    Stopped because: failed\n"
            } else {
                ""
            };
            return reply(
                client,
                &format!(
                    "Service: {name}\n    State: {state}\n    Type: {}\n{why}+OK\n",
                    j.kind
                ),
            );
        }
        "hold" => {
            let duration = args.next().unwrap_or("");
            if args.next().is_some() {
                return reply(client, "-ERR invalid hold arguments\n");
            }
            return match plan.hold(id, duration) {
                Ok(()) => reply(client, "+OK\n"),
                Err(e) => reply(client, &format!("-ERR {e}\n")),
            };
        }
        "release" => {
            plan.release(id);
            return reply(client, "+OK\n");
        }
        "start" | "start-one" | "restart" if j.hold.is_some_and(|h| !h.up) => {
            return reply(client, "-ERR unit held down\n");
        }
        "start" => plan.start(id),
        // The controller has already ordered the dependencies. Do not retry
        // an optional failed oneshot while processing its weak dependents.
        "start-one" => plan.start_jobs(id, false),
        "restart" => plan.stop(id, true),
        "stop" => {
            if !ignore && j.state == Down && !j.run.restart {
                return reply(client, "-ERR already stopped\n");
            }
            plan.stop(id, false);
        }
        _ => return reply(client, "-ERR unsupported command\n"),
    }
    if nowait {
        reply(client, "+OK\n");
    } else {
        clients.push(Pending {
            name: name.into(),
            start: op != "stop",
            client,
        });
    }
}
enum Boot {
    Automatic,
    Deferred,
}

fn serve(
    mut plan: Plan,
    path: &Path,
    socket: &Path,
    finalizer: Option<&str>,
    scope: &str,
    sandbox: Option<&Path>,
    boot: Boot,
) -> Result<i32> {
    let user_session = scope.starts_with("user@");
    // A generation client must see the pinned directory identity. Preserve
    // the historical short name for fixed, precompiled user sessions.
    let display_scope = if user_session && sandbox.is_none() {
        scope.split_once(':').map_or(scope, |(name, _)| name)
    } else {
        scope
    };
    let ep = checked(unsafe { ni_epoll() })?;
    let signals = checked(unsafe { ni_signals() })?;
    let listener = UnixListener::bind(socket).map_err(err)?;
    fs::set_permissions(socket, Permissions::from_mode(0o600)).map_err(err)?;
    let binding = activation::identity(socket).map_err(err)?;
    listener.set_nonblocking(true).map_err(err)?;
    checked(unsafe { ni_add(ep, signals) })?;
    checked(unsafe { ni_add(ep, listener.as_raw_fd()) })?;
    let mut requests: HashMap<i32, (UnixStream, Vec<u8>, Instant)> = HashMap::new();
    let mut pending: Vec<Pending> = Vec::new();
    let mut outputs = observe::Outputs::default();
    let mut shutdown = 0;
    let mut limit = None;
    // A coordinator can now validate the package and service journals
    // through the live socket before any saved job has a chance to run.
    match boot {
        Boot::Automatic => plan.start(plan.ids["boot"]),
        Boot::Deferred => plan.defer_boot = true,
    }
    loop {
        if shutdown != 0 && limit.is_none() {
            limit = deadline(120000);
            for j in &mut plan.jobs {
                j.cancel_retry();
                j.run.restart = false;
                if j.state == Waiting {
                    j.state = Down;
                }
                if matches!(j.state, Up | Starting) {
                    j.state = Stopping;
                    j.run.ready = None;
                    j.run.until = None;
                }
            }
        }
        plan.schedule(ep);
        let mut i = 0;
        while i < pending.len() {
            let p = &pending[i];
            let j = plan.ids.get(&p.name).map(|id| &plan.jobs[*id]);
            let state = j.map_or(Down, |j| j.state);
            if matches!(state, Up | Down) && !j.is_some_and(|j| j.run.restart) {
                let p = pending.swap_remove(i);
                reply(
                    p.client,
                    if p.start == (state == Up) && !j.is_some_and(|j| j.run.failed) {
                        "+OK\n"
                    } else {
                        "-ERR job failed or cancelled\n"
                    },
                );
            } else {
                i += 1;
            }
        }
        if let Some(end) = limit {
            if plan.jobs.iter().all(|j| j.state == Down) || Instant::now() >= end {
                break;
            }
        }
        requests.retain(|_, (_, _, at)| at.elapsed() < Duration::from_secs(3));
        outputs.expire();
        let mut timeout = plan.timeout();
        if shutdown != 0 || !requests.is_empty() || outputs.len() != 0 {
            timeout = if timeout < 0 { 500 } else { timeout.min(500) };
        }
        let fd = unsafe { ni_next(ep, timeout) };
        if fd == -2 {
            return Err(err(io::Error::last_os_error()));
        }
        if fd < 0 {
            continue;
        }
        plan.expire_holds();
        if fd == signals {
            loop {
                match unsafe { ni_signal(signals) } {
                    0 => break,
                    17 => plan.reap(),
                    2 | 15 if user_session => shutdown = 1,
                    1 | 10 | 12 if user_session => (),
                    2 | 12 => shutdown = 2,
                    10 | 15 => shutdown = 1,
                    1 if shutdown == 0 && sandbox.is_none() => {
                        if let Err(e) = plan.reload(path) {
                            eprintln!("ninit: {e}");
                        }
                    }
                    _ => {}
                }
            }
        } else if fd == listener.as_raw_fd() {
            if let Ok((c, _)) = listener.accept() {
                if requests.len() + pending.len() + outputs.len() >= 256
                    || c.set_nonblocking(true).is_err()
                {
                    continue;
                }
                let fd = c.as_raw_fd();
                if unsafe { ni_add(ep, fd) } == 0 {
                    requests.insert(fd, (c, Vec::new(), Instant::now()));
                }
            }
        } else if let Some((mut c, mut bytes, at)) = requests.remove(&fd) {
            let mut b = [0; 512];
            if let Ok(n) = c.read(&mut b) {
                bytes.extend_from_slice(&b[..n]);
                if n == 0 || bytes.len() > 4096 {
                    continue;
                }
                if bytes.contains(&b'\n') {
                    if shutdown != 0 {
                        reply(c, "-ERR shutting down\n");
                    } else if let Ok(line) = std::str::from_utf8(&bytes) {
                        // Named clients qualify every command. A socket moved
                        // into another session must never accept it there.
                        let line = match line.split_once(' ') {
                            Some((requested, rest)) if requested == scope && user_session => rest,
                            Some((requested, _)) if requested.starts_with("user@") => {
                                reply(c, "-ERR wrong user session\n");
                                continue;
                            }
                            _ => line,
                        };
                        match line.trim_end() {
                            "snapshot 0 0 0" | "snapshot 0 0 0 full" => {
                                let data = plan
                                    .snapshot(display_scope, line.trim_end().ends_with(" full"));
                                outputs.send(ep, c, data);
                            }
                            _ => request(
                                &mut plan,
                                path,
                                line,
                                &mut pending,
                                c,
                                &mut shutdown,
                                sandbox,
                                user_session,
                            ),
                        }
                    }
                } else {
                    requests.insert(fd, (c, bytes, at));
                }
            }
        } else if !outputs.writable(fd) {
            plan.notify(fd);
        }
    }
    drop(plan);
    if activation::identity(socket).is_ok_and(|id| id == binding) {
        let _ = fs::remove_file(socket);
    }
    if let Some(script) = finalizer {
        let mut cmd = Command::new(script);
        cmd.arg(shutdown.to_string());
        match spawn(&mut cmd, -1, -1) {
            Ok(pid) => {
                let mut ok = 0;
                let end = Instant::now() + Duration::from_secs(45);
                while Instant::now() < end {
                    let p = unsafe { ni_reap(&mut ok) };
                    if p == pid {
                        break;
                    }
                    if p <= 0 {
                        std::thread::sleep(Duration::from_millis(20));
                    }
                }
            }
            Err(e) => eprintln!("ninit: final cleanup: {e}"),
        }
    }
    Ok(shutdown)
}
fn control(args: &[String]) -> Result<()> {
    let mut args = args.iter();
    let mut selected = None;
    let mut session = None;
    let mut flags = [0; 3];
    let mut guard = None;
    let mut words = vec![];
    while let Some(a) = args.next() {
        match a.as_str() {
            "-p" | "--user" if selected.is_some() || session.is_some() => {
                return Err("choose one socket or user session".into());
            }
            "-p" => selected = Some(args.next().ok_or("missing socket")?.as_str()),
            "--user" => {
                session = Some(user::Session::open(
                    args.next().ok_or("missing user session")?,
                )?)
            }
            "--if-revision" => {
                let token = args.next().ok_or("missing revision")?;
                if guard.is_some() || token.is_empty() || token.contains(char::is_whitespace) {
                    return Err("invalid revision".into());
                }
                guard = Some(token);
            }
            "-q" | "--quiet" => (),
            "--no-wait" => flags[0] = 1,
            "--force" | "-f" => flags[1] = 1,
            "--ignore-unstarted" => flags[2] = 1,
            _ if !a.contains(char::is_whitespace) => words.push(a.as_str()),
            _ => return Err("invalid argument".into()),
        }
    }
    let timed_hold = words.first() == Some(&"hold") && words.len() == 3 && guard.is_none();
    if words.is_empty() || (words.len() > 2 && !timed_hold) {
        return Err("usage: ninitctl [-p SOCKET | --user NAME] COMMAND [NAME]".into());
    }
    let named_socket = session
        .as_ref()
        .map(user::Session::control_socket)
        .transpose()?;
    let socket = named_socket
        .as_deref()
        .or(selected)
        .unwrap_or("/run/ninitctl");
    let address = |op: &str| match &session {
        Some(s) => format!("{} {op}", s.scope),
        None => op.to_owned(),
    };
    if timed_hold {
        let text = query::exchange(
            socket,
            &address("hold"),
            flags,
            &format!("{} {}", words[1], words[2]),
        )?;
        print!("{text}");
        return Ok(());
    }
    let op = match guard {
        Some(revision) => format!("if {revision} {}", words[0]),
        None => words[0].to_owned(),
    };
    let text = query::exchange(
        socket,
        &address(&op),
        flags,
        words.get(1).copied().unwrap_or(""),
    )?;
    print!("{text}");
    Ok(())
}

fn main() {
    let args: Vec<_> = env::args().collect();
    if process::id() == 1 {
        let result = std::panic::catch_unwind(|| {
            if let [op, root, finalizer] = &args[1..] {
                if op == "--sandbox-manager" {
                    return sandbox::run(Path::new(root), Some(finalizer));
                }
            }
            let path = Path::new("/run/units/.db/ninit");
            serve(
                Plan::for_manager(path)?,
                path,
                Path::new("/run/ninitctl"),
                args.get(1).map(String::as_str),
                "system",
                None,
                Boot::Automatic,
            )
        });
        if let Ok(Ok(mode)) = result {
            unsafe {
                ni_power(mode);
            }
        }
        eprintln!("ninit: PID 1 failure: {result:?}. Holding for recovery.");
        loop {
            let mut ok = 0;
            unsafe {
                ni_reap(&mut ok);
            }
            std::thread::sleep(Duration::from_millis(100));
        }
    }
    if args.get(1).is_some_and(|s| s == "--query") {
        process::exit(query::query(Path::new("/run/units"), &args[2..]).unwrap_or(125));
    }
    let result = match &args[1..] {
        [op, old, new, state] if op == "--switch-plan" => {
            switch::plan(Path::new(old), Path::new(new), Path::new(state))
        }
        [op, name, options @ ..]
            if op == "--user"
                && (options.is_empty()
                    || matches!(options, [flag] if flag == "--generations")
                    || matches!(options, [flag, mode] if flag == "--generations" && mode == "--defer-boot"))
                && Path::new(&args[0])
                    .file_name()
                    .is_none_or(|n| n != "ninitctl") =>
        {
            let boot = if options.len() == 2 {
                Boot::Deferred
            } else {
                Boot::Automatic
            };
            user::run(name, !options.is_empty(), boot)
        }
        [op, root] if op == "--journal" => journal::serve(Path::new(root)),
        [op, path] if op == "--check" => Plan::read(Path::new(path)).map(|_| ()),
        [op, root] if op == "--sandbox-manager" => sandbox::run(Path::new(root), None).map(|_| ()),
        [op, path, socket] if op == "--test-manager" => {
            let path = Path::new(path);
            Plan::for_manager(path)
                .and_then(|plan| {
                    serve(
                        plan,
                        path,
                        Path::new(socket),
                        None,
                        "test",
                        None,
                        Boot::Automatic,
                    )
                })
                .map(|_| ())
        }
        _ => control(&args[1..]),
    };
    if let Err(e) = result {
        eprintln!("ninit: {e}");
        process::exit(1);
    }
}
