//! Only PID 1 can provision a cgroup. Creation never reuses or modifies a
//! pre-existing leaf. The child joins through an already open cgroup.procs.
use super::{
    isolation::{Isolation, Profile, Workload},
    Plan, Result,
};
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::fd::AsRawFd;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{self, Command};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

unsafe extern "C" {
    fn ni_cgroup2() -> i32;
    fn ni_isolate(fd: i32, basic: i32, private_net: i32) -> i32;
}

const ROOT: &str = "/sys/fs/cgroup";
pub(super) const REQUIRES_PID1: &str = "cgroup limits require PID 1";
static LEAF: AtomicU64 = AtomicU64::new(1);

impl Plan {
    pub(super) fn for_manager(path: &Path) -> Result<Self> {
        let plan = Self::read(path)?;
        plan.check_manager()?;
        Ok(plan)
    }

    pub(super) fn check_manager(&self) -> Result<()> {
        if process::id() != 1 && self.jobs.iter().any(|j| j.isolation.limited()) {
            return Err(REQUIRES_PID1.into());
        }
        Ok(())
    }
}

pub(super) struct Group {
    path: PathBuf,
    draining_since: Option<Instant>,
}

fn write(path: &Path, key: &str, value: &str) -> io::Result<()> {
    // No create, truncate, or fallback to a different cgroup hierarchy.
    File::options()
        .write(true)
        .open(path.join(key))?
        .write_all(value.as_bytes())
}

fn limit(path: &Path, key: &str, value: &str) -> io::Result<()> {
    write(path, key, value)?;
    if fs::read_to_string(path.join(key))?.trim() != value {
        return Err(io::Error::other(format!("{key} did not accept {value}")));
    }
    Ok(())
}

impl Group {
    fn create(settings: Isolation) -> io::Result<Self> {
        if process::id() != 1 {
            return Err(io::Error::other(REQUIRES_PID1));
        }
        // SAFETY: checks the type of the fixed mount point, no arguments.
        if unsafe { ni_cgroup2() } < 0 {
            return Err(io::Error::last_os_error());
        }
        let root = Path::new(ROOT);
        let mut controllers = Vec::new();
        if settings.cpu_percent.is_some() || settings.workload.is_some() {
            controllers.push("+cpu");
        }
        if settings.memory_max.is_some() {
            controllers.push("+memory");
        }
        write(root, "cgroup.subtree_control", &controllers.join(" "))?;

        let id = LEAF.fetch_add(1, Ordering::Relaxed);
        let path = root.join(format!("ninit.{id}"));
        fs::create_dir(&path)?;
        let result = (|| {
            if let Some(workload) = settings.workload {
                let weight = match workload {
                    Workload::Background => "25",
                    Workload::Normal => "100",
                    Workload::Interactive => "400",
                };
                limit(&path, "cpu.weight", weight)?;
            }
            if let Some(percent) = settings.cpu_percent {
                limit(&path, "cpu.max", &format!("{} 100000", percent * 1000))?;
            }
            if let Some(bytes) = settings.memory_max {
                limit(&path, "memory.max", &bytes.to_string())?;
            }
            // Refuse to start if leftover descendants cannot be reaped.
            File::options().write(true).open(path.join("cgroup.kill"))?;
            Ok(())
        })();
        if let Err(e) = result {
            let _ = fs::remove_dir(&path);
            return Err(e);
        }
        Ok(Self {
            path,
            draining_since: None,
        })
    }

    pub(super) fn draining(&self) -> bool {
        self.draining_since.is_some()
    }

    // cgroup.kill is asynchronous. Let the supervisor process other jobs and
    // service control sockets while waiting for the leaf to become empty.
    pub(super) fn retire(&mut self) -> io::Result<bool> {
        match fs::remove_dir(&self.path) {
            Ok(()) => return Ok(true),
            Err(e) if e.kind() == io::ErrorKind::ResourceBusy => (),
            Err(e) => return Err(e),
        }
        match self.draining_since {
            None => {
                write(&self.path, "cgroup.kill", "1")?;
                self.draining_since = Some(Instant::now());
            }
            Some(t) if t.elapsed() >= Duration::from_secs(5) => {
                return Err(io::Error::other(format!(
                    "{} remains populated after cgroup.kill",
                    self.path.display()
                )));
            }
            Some(_) => (),
        }
        Ok(false)
    }
}

pub(super) fn prepare(
    cmd: &mut Command,
    settings: Isolation,
    group: &mut Option<Box<Group>>,
) -> io::Result<()> {
    if !settings.requested() {
        return Ok(());
    }
    if settings.limited() && group.is_none() {
        *group = Some(Box::new(Group::create(settings)?));
    }
    let file = group
        .as_ref()
        .map(|g| {
            File::options()
                .write(true)
                .open(g.path.join("cgroup.procs"))
        })
        .transpose()?;
    let basic = i32::from(settings.profile != Profile::Inherit);
    let net = i32::from(settings.profile == Profile::PrivateNet);
    // SAFETY: registered before credential changes, using only syscalls and
    // pre-opened descriptors. Rust closes the CLOEXEC file at successful exec.
    unsafe {
        cmd.pre_exec(move || {
            let fd = file.as_ref().map_or(-1, AsRawFd::as_raw_fd);
            if ni_isolate(fd, basic, net) < 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(())
        });
    }
    Ok(())
}
