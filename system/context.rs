//! Inputs specific to the system manager, including the immutable boot settings.
use super::{bytes, nith, require, Draft};
use std::fs;
use std::io;
use std::path::Path;

pub(super) const ROOT: &str = "/run/nixith-system";
pub(super) const PACKAGES: &str = "/var/lib/nit";
pub(super) const SERVICES: &str = "/run/nith";
pub(super) const PROJECT: &str = "/etc/nixith/source";
pub(super) const HELP: &str = "\
nixith source        Show the system.nith path
nixith edit          Edit the project in vi
nixith add NAME...   Select packages in system.nith, then review and apply
nixith remove NAME...  Move packages to optional in system.nith
nixith ps [NAME]     Show service states and current process IDs
nixith enable NAME...  Add declared services to boot in system.nith
nixith disable NAME... Remove direct boot requirements in system.nith
nixith status        Show active packages and services
nixith why [--draft] NAME  Trace a service back to boot in the selected or draft graph
nixith plan          Check the proposed package and service changes
nixith apply         Apply a checked project to this VM
nixith rollback      Return both selections to the previous successful pair
nixith recover       Resolve an interrupted change
This is a root VM in RAM. Type off to shut down.";

pub(super) const ENTRY: &str = "system.nith";
pub(super) const ACTIVE: &str = ENTRY;
pub(super) const EXAMPLE: &str = "/etc/nixith/source/report.nith";
pub(super) const REPORT: &str = "/run/report.log";
pub(super) const CATALOG: &str = "/etc/nixith/source/catalog.lock";
pub(super) const SCOPE: &str = "sandbox@";
pub(super) const EDIT: &[&str] = &["packages"];
pub(super) const GUARD: &str = "run inside preview system only";

pub(super) fn extra_inputs(draft: &Draft) -> io::Result<()> {
    let source = Path::new(PROJECT);
    fs::create_dir(draft.0.join("etc"))?;
    for name in ["os-release", "passwd", "group", "motd", "hosts"] {
        fs::write(
            draft.0.join("etc").join(name),
            bytes(&source.join("etc").join(name))?,
        )?;
    }
    Ok(())
}

pub(super) fn unchanged(draft: &Draft) -> io::Result<bool> {
    same_files(&Path::new(PROJECT).join("etc"), &draft.0.join("etc"))
}

fn same_files(a: &Path, b: &Path) -> io::Result<bool> {
    if !a.symlink_metadata()?.is_dir() || !b.symlink_metadata()?.is_dir() {
        return Ok(false);
    }
    let mut count = 0;
    for entry in fs::read_dir(a)? {
        let entry = entry?;
        let peer = b.join(entry.file_name());
        if entry.file_type()?.is_dir() {
            if !same_files(&entry.path(), &peer)? {
                return Ok(false);
            }
        } else if bytes(&entry.path())? != bytes(&peer)? {
            return Ok(false);
        }
        count += 1;
    }
    Ok(fs::read_dir(b)?.try_fold(0, |n, e| e.map(|_| n + 1))? == count)
}

fn settings(path: &Path) -> io::Result<Vec<String>> {
    Ok(fs::read_to_string(path)?
        .lines()
        .filter(|s| !s.starts_with("exec\t"))
        .map(str::to_owned)
        .collect())
}

pub(super) fn compile(draft: &Draft) -> io::Result<()> {
    let export = draft.path("export");
    nith(&["system", &draft.path("system.nith"), &export])?;
    let boot = Path::new("/run/boot-config");
    let dir = Path::new(&export);
    require(
        settings(&dir.join("settings"))? == settings(&boot.join("settings"))?
            && same_files(&dir.join("etc"), &boot.join("etc"))?,
        "use nixith-vm apply on the host for changes outside packages and services",
    )?;
    Ok(())
}
