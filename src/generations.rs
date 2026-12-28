//! Private generation storage for ninit --sandbox-manager and ninit --user NAME --generations.
use crate::{live::Snapshot, plan, state, Unit};
use std::fs::{self, File};
use std::io;
use std::os::unix::fs::{symlink, DirBuilderExt, FileTypeExt, MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};

fn mkdir(path: &Path) -> io::Result<()> {
    fs::DirBuilder::new().mode(0o700).create(path)
}

pub fn sync(path: &Path) -> io::Result<()> {
    File::open(path)?.sync_all()
}

pub fn init(root: &Path, units: &[Unit]) -> io::Result<()> {
    mkdir(root)?;
    mkdir(&root.join("generations"))?;
    write(root, 1, units)?;
    symlink("generations/1", root.join("current"))?;
    sync(root)?;
    sync(
        root.parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or(Path::new(".")),
    )
}

fn write(root: &Path, id: u64, units: &[Unit]) -> io::Result<()> {
    let dir = root.join("generations").join(id.to_string());
    plan::write(units, &dir)?;
    for item in ["plan", "dispatch"] {
        let path = dir.join(item);
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600))?;
        sync(&path)?;
    }
    sync(&dir)?;
    sync(&root.join("generations"))
}

pub fn add(root: &Path, units: &[Unit]) -> io::Result<u64> {
    let mut last = 0;
    for entry in fs::read_dir(root.join("generations"))? {
        let name = entry?.file_name();
        last = last.max(state::number(name.to_str().unwrap_or(""))?);
    }
    let id = last
        .checked_add(1)
        .ok_or_else(|| io::Error::other("no more generation IDs"))?;
    write(root, id, units)?;
    Ok(id)
}

pub fn read(root: &Path, id: u64) -> io::Result<Vec<Unit>> {
    let dir = state::generation(root, id)?;
    if fs::read(dir.join("dispatch"))? != b"00001202" {
        return Err(io::Error::other("invalid generation dispatch"));
    }
    plan::decode(&fs::read_to_string(dir.join("plan"))?).map_err(io::Error::other)
}

pub struct Controller<'a> {
    pub root: &'a Path,
    pub socket: PathBuf,
    dir: File,
}

impl<'a> Controller<'a> {
    pub fn open(root: &'a Path) -> io::Result<Self> {
        let dir = state::private_dir(root)?;
        dir.try_lock()
            .map_err(|e| io::Error::other(format!("another Nith transaction: {e}")))?;
        let socket = root.join("ctl");
        let meta = socket.symlink_metadata()?;
        if !meta.file_type().is_socket()
            || meta.uid() != dir.metadata()?.uid()
            || meta.mode() & 0o077 != 0
            || meta.nlink() != 1
        {
            return Err(io::Error::other("expected private control socket"));
        }
        Ok(Self { root, socket, dir })
    }

    pub fn snapshot(&self) -> io::Result<Snapshot> {
        let snapshot = Snapshot::read(&self.socket).map_err(io::Error::other)?;
        if snapshot.scope.starts_with("user@") && snapshot.scope.contains(':') {
            let runtime = std::env::var_os("XDG_RUNTIME_DIR")
                .map(PathBuf::from)
                .ok_or_else(|| io::Error::other("missing XDG_RUNTIME_DIR"))?;
            let name = self
                .root
                .file_name()
                .and_then(|s| s.to_str())
                .and_then(|s| s.strip_prefix("ninit-"))
                .ok_or_else(|| io::Error::other("expected a named user session directory"))?;
            state::private_dir(&runtime)?;
            if self.root.parent() != Some(runtime.as_path())
                || !runtime.is_absolute()
                || runtime.canonicalize()? != runtime
                || snapshot.scope != state::user_scope(name, &self.dir)?
            {
                return Err(io::Error::other("wrong user session for this directory"));
            }
        } else if snapshot.scope != state::scope(&self.dir)? {
            return Err(io::Error::other(
                "expected sandbox manager for this directory",
            ));
        }
        Ok(snapshot)
    }

    pub fn check(&self, snapshot: &Snapshot) -> io::Result<u64> {
        let id = state::current(self.root)?;
        if snapshot.units != read(self.root, id)? {
            return Err(io::Error::other(
                "running graph differs from current generation",
            ));
        }
        Ok(id)
    }
}
