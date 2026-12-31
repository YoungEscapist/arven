//! Generation activation for explicit private managers and named user sessions.
use super::{err, serve, state, Job, Plan, Result, State};
use std::fs::{self, File};
use std::os::unix::fs::{symlink, FileTypeExt};
use std::path::Path;

// Keep the manager lock separate from the client's root transaction lock.
pub(super) fn prepare(root: &Path) -> Result<(File, Plan)> {
    let owner = state::private_dir(&root.join("generations")).map_err(err)?;
    owner
        .try_lock()
        .map_err(|e| format!("sandbox manager already running: {e}"))?;
    state::current(root).map_err(err)?;
    let path = root.join("current");
    let plan = Plan::for_manager(&path)?;
    let pending = root.join(".activating");
    if pending.symlink_metadata().is_ok_and(|m| m.is_symlink()) {
        // A crash before rename leaves the previous current link in place.
        fs::remove_file(pending).map_err(err)?;
    }
    Ok((owner, plan))
}

pub(super) fn run(root: &Path, finalizer: Option<&str>) -> Result<i32> {
    let dir = state::private_dir(root).map_err(err)?;
    let scope = state::scope(&dir).map_err(err)?;
    let (_owner, plan) = prepare(root)?;
    let path = root.join("current");
    let socket = root.join("ctl");
    if socket
        .symlink_metadata()
        .is_ok_and(|m| m.file_type().is_socket())
    {
        // A killed manager can leave its pathname behind. Only remove it
        // after acquiring the separate, lifetime manager lock.
        fs::remove_file(&socket).map_err(err)?;
    }
    serve(
        plan,
        &path,
        &socket,
        finalizer,
        &scope,
        Some(root),
        super::Boot::Automatic,
    )
}

impl Plan {
    fn same_job(&self, job: &Job, next: &Self) -> bool {
        let new = &next.jobs[next.ids[&job.name]];
        job.kind == new.kind
            && job.notify == new.notify
            && job.cwd == new.cwd
            && job.credentials == new.credentials
            && job.isolation == new.isolation
            && job.log == new.log
            && job.listen == new.listen
            && job.start_ms == new.start_ms
            && job.stop_ms == new.stop_ms
            && job.up == new.up
            && job.down == new.down
            && job.logger == new.logger
            && job.policy() == new.policy()
            && job
                .deps
                .iter()
                .map(|(k, i)| (k, &self.jobs[*i].name))
                .eq(new.deps.iter().map(|(k, i)| (k, &next.jobs[*i].name)))
    }

    pub(super) fn activate(&mut self, root: &Path, name: &str) -> Result<()> {
        let id = state::number(name).map_err(err)?;
        let dir = state::generation(root, id).map_err(err)?;
        let next = Self::read(&dir)?;
        self.validate_reload(&next)?;
        for job in &self.jobs {
            if job.run.restart || !matches!(job.state, State::Up | State::Down) {
                return Err(format!("{} is changing", job.name));
            }
            if job.state == State::Up && !self.same_job(job, &next) {
                return Err(format!("stop {} before changing its definition", job.name));
            }
        }
        let temp = root.join(".activating");
        let target = format!("generations/{id}");
        symlink(&target, &temp).map_err(err)?;
        if let Err(e) = fs::rename(&temp, root.join("current")) {
            let _ = fs::remove_file(&temp);
            return Err(err(e));
        }
        // No fallible work between publishing the link and moving runtime
        // state. A later fsync error is visible to the transaction controller.
        self.adopt(next);
        File::open(root).and_then(|f| f.sync_all()).map_err(err)
    }
}
