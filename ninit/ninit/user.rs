//! A user session is a private service tree, optionally with generations. The manager and
//! ninitctl resolve its name in the same XDG runtime directory.
use super::{err, serve, state, Boot, Plan, Result};
use std::env;
use std::ffi::CString;
use std::fs::{self, File};
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::path::{Path, PathBuf};

unsafe extern "C" {
    fn geteuid() -> u32;
    fn getuid() -> u32;
    fn getegid() -> u32;
    fn getgid() -> u32;
    fn ni_connect(path: *const u8) -> i32;
}

fn pinned(dir: &File) -> PathBuf {
    PathBuf::from(format!("/proc/self/fd/{}", dir.as_raw_fd()))
}

pub(super) struct Session {
    dir: File,
    uid: u32,
    pub scope: String,
}

impl Session {
    pub fn open(name: &str) -> Result<Self> {
        if !state::valid_session_name(name) {
            return Err("invalid user session name".into());
        }
        // SAFETY: Linux get*id functions take no arguments and cannot fail.
        let (uid, euid, gid, egid) = unsafe { (getuid(), geteuid(), getgid(), getegid()) };
        if uid == 0 || uid != euid || gid != egid {
            return Err("--user requires an ordinary, non-root account".into());
        }
        let path = PathBuf::from(env::var_os("XDG_RUNTIME_DIR").ok_or("missing XDG_RUNTIME_DIR")?);
        if !path.is_absolute() || path.canonicalize().map_err(err)? != path {
            return Err("expected absolute XDG_RUNTIME_DIR without symlinks or '..'".into());
        }
        let runtime = state::private_dir(&path).map_err(err)?;
        let dir =
            state::private_dir(&pinned(&runtime).join(format!("ninit-{name}"))).map_err(err)?;
        // The same name can occur in two different runtime directories.
        // Include the pinned directory identity in named control requests,
        // keeping the displayed snapshot scope independent of the filesystem.
        let scope = state::user_scope(name, &dir).map_err(err)?;
        Ok(Self { dir, uid, scope })
    }

    pub fn control_socket(&self) -> Result<String> {
        let path = pinned(&self.dir).join("ctl");
        let meta = path.symlink_metadata().map_err(err)?;
        if !meta.file_type().is_socket()
            || meta.uid() != self.uid
            || meta.mode() & 0o077 != 0
            || meta.nlink() != 1
        {
            return Err("expected a private user session socket".into());
        }
        // The entire path is generated from our own decimal descriptor.
        Ok(path.to_string_lossy().into_owned())
    }

    fn remove_stale(&self, path: &Path) -> Result<()> {
        match path.symlink_metadata() {
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
            Err(e) => return Err(err(e)),
            Ok(_) => {}
        }
        let socket = CString::new(self.control_socket()?).map_err(err)?;
        // Do not unlink a live listener, even if it belongs to a different
        // program that did not take the session lock. Probe without blocking.
        // SAFETY: socket is a live NUL-terminated buffer for the whole call.
        let fd = unsafe { ni_connect(socket.as_ptr().cast()) };
        if fd >= 0 {
            // SAFETY: ni_connect transferred its newly created descriptor.
            drop(unsafe { OwnedFd::from_raw_fd(fd) });
            return Err("user session socket already in use".into());
        }
        let error = io::Error::last_os_error();
        if error.kind() != io::ErrorKind::ConnectionRefused {
            return Err(err(error));
        }
        fs::remove_file(path).map_err(err)
    }
}

fn fixed_plan(session: &Session, root: &Path) -> Result<Plan> {
    if root.join("generations").symlink_metadata().is_ok() {
        return Err("start this user session with --generations".into());
    }
    session
        .dir
        .try_lock()
        .map_err(|e| format!("user session already running: {e}"))?;
    for file in ["plan", "dispatch"] {
        let meta = root.join(file).symlink_metadata().map_err(err)?;
        if !meta.is_file()
            || meta.uid() != session.uid
            || meta.mode() & 0o022 != 0
            || meta.nlink() != 1
        {
            return Err(format!("invalid user session {file}"));
        }
    }
    Plan::for_manager(root)
}

pub(super) fn run(name: &str, generations: bool, boot: Boot) -> Result<()> {
    let session = Session::open(name)?;
    let root = pinned(&session.dir);
    let (_owner, plan) = if generations {
        if root.join("plan").symlink_metadata().is_ok()
            || root.join("dispatch").symlink_metadata().is_ok()
        {
            return Err("expected nith init-state for --generations".into());
        }
        let (owner, plan) = super::sandbox::prepare(&root)?;
        (Some(owner), plan)
    } else {
        (None, fixed_plan(&session, &root)?)
    };
    let socket = root.join("ctl");
    session.remove_stale(&socket)?;
    // Shell credentials and agent sockets are not implicit service inputs.
    // No threads or children exist at this point.
    for (key, _) in env::vars_os() {
        if !matches!(
            key.to_str(),
            Some(
                "HOME"
                    | "PATH"
                    | "USER"
                    | "LOGNAME"
                    | "SHELL"
                    | "LANG"
                    | "LC_ALL"
                    | "XDG_RUNTIME_DIR"
                    | "XDG_CONFIG_HOME"
                    | "XDG_DATA_HOME"
                    | "XDG_CACHE_HOME"
                    | "XDG_STATE_HOME"
                    | "DISPLAY"
                    | "WAYLAND_DISPLAY"
                    | "XAUTHORITY"
                    | "DBUS_SESSION_BUS_ADDRESS"
            )
        ) {
            // SAFETY: this is a single-threaded manager before its first spawn.
            unsafe { env::remove_var(&key) };
        }
    }
    let state = generations.then_some(root.as_path());
    serve(plan, &root, &socket, None, &session.scope, state, boot).map(|_| ())
}
