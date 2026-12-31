//! Fixed paths inside the UID 1000 preview. No host paths or manager names are
//! taken from environment variables, command line arguments or saved files.
use super::{bytes, command_output, require, Draft};
use std::fs;
use std::io;
use std::os::unix::fs::MetadataExt;
use std::path::Path;

pub(super) const ROOT: &str = "/run/user/1000/nixith";
#[cfg(not(source_profile))]
pub(super) const PACKAGES: &str = "/run/user/1000/nit";
#[cfg(source_profile)]
pub(super) const PACKAGES: &str = "/home/demo/.nit-source";
pub(super) const SERVICES: &str = "/run/user/1000/ninit-demo";
pub(super) const PROJECT: &str = "/home/demo";
pub(super) const ENTRY: &str = "profile.nith";
pub(super) const ACTIVE: &str = "export/profile.nith";
pub(super) const EXAMPLE: &str = "/etc/nixith/user/report.nith";
pub(super) const REPORT: &str = "/home/demo/report.log";
pub(super) const CATALOG: &str = "/etc/nit/available.lock";
pub(super) const SCOPE: &str = "user@demo:";
pub(super) const EDIT: &[&str] = &["packages", "--user"];
#[cfg(installed)]
pub(super) const GUARD: &str = "run as demo on the installed NixithOS console";
#[cfg(not(installed))]
pub(super) const GUARD: &str = "run as demo inside preview user --packages";
pub(super) const HELP: &str = "\
nixith source          Show the profile.nith path
nixith edit            Edit your profile in vi
nixith add NAME...     Select packages in profile.nith
nixith remove NAME...  Move packages to optional in profile.nith
nixith ps [NAME]       Show service states and current process IDs
nixith enable NAME...  Add declared services to boot in profile.nith
nixith disable NAME... Remove direct boot requirements in profile.nith
nixith status          Show active personal packages and services
nixith why [--draft] NAME  Trace a service back to boot in the selected or draft graph
nixith plan [demo]     Check the package and service changes
nixith apply [demo]    Apply a checked profile to the user session
nixith rollback        Return both selections to the previous successful pair
nixith recover         Resolve an interrupted change
This profile belongs to demo (UID 1000). Type off to shut down.";

pub(super) fn check_identity() -> io::Result<()> {
    require(fs::metadata("/proc/self")?.uid() == 1000, GUARD)
}

pub(super) fn check_session() -> io::Result<()> {
    check_identity()?;
    for folder in [ROOT, PACKAGES, SERVICES, PROJECT] {
        let path = Path::new(folder);
        let info = path.symlink_metadata()?;
        require(
            info.is_dir()
                && info.uid() == 1000
                && info.mode() & 0o077 == 0
                && path.canonicalize()? == path,
            "expected private demo session directories",
        )?;
    }
    Ok(())
}

pub(super) fn compile(draft: &Draft) -> io::Result<()> {
    compile_output(draft, true)
}

pub(super) fn compile_output(draft: &Draft, diagnostics: bool) -> io::Result<()> {
    let target = format!("{}-linux", std::env::consts::ARCH);
    let result = command_output(
        "/bin/nith",
        &[
            "profile",
            "--commands",
            "--system",
            &target,
            &draft.path(ENTRY),
            &draft.path("export"),
        ],
        diagnostics,
    );
    let commands = result.map_err(|error| {
        if diagnostics && super::requests::enabled() {
            // Diagnostics must not change the failure or apply an incomplete plan.
            let _ = super::requests::explain(draft);
        }
        error
    })?;
    super::programs::check(&commands, diagnostics)?;
    // Only the private, target-specific copy is sent to ninit. The source
    // remains portable and the trust check of the selected lock belongs to nit.
    require(
        bytes(&draft.0.join("catalog.lock"))? == bytes(&draft.0.join("export/catalog.lock"))?,
        "unexpected catalogue in the compiled profile",
    )
}
