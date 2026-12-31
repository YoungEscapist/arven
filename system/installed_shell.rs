//! Test a Workstation utility selection in a child shell. Never source project
//! text, the parent shell's ENV or its login/logout hooks.
use super::{require, session_line, Draft, Project, SESSION};
use std::collections::BTreeSet;
use std::fs;
use std::io::{self, IsTerminal};
use std::os::unix::fs::{symlink, DirBuilderExt, MetadataExt};
use std::os::unix::process::ExitStatusExt;
use std::path::Path;
use std::process::{Command, ExitStatus, Stdio};

const APPLETS: &str = "/libexec/uutils";
const BUSYBOX: &str = "/bin/busybox";
const EXTRAS: &[&str] = &[
    "awk", "clear", "find", "free", "grep", "less", "sed", "tar", "top", "uptime", "vi",
];

fn selection<'a>(
    image: &Project,
    next: &'a Project,
    safe: bool,
    installed_busybox: bool,
) -> io::Result<Option<&'a BTreeSet<String>>> {
    let enabled = match next.values["utilities"].as_str() {
        "busybox" => false,
        "uutils" => true,
        "(wizard)" => !safe && !installed_busybox && !next.tools.is_empty(),
        _ => return Err(io::Error::other("invalid utilities setting")),
    };
    if !enabled {
        return Ok(None);
    }
    require(!safe, "only BusyBox is available in recovery")?;
    require(
        !next.tools.is_empty() && next.tools.is_subset(&image.tools),
        "the image must include all requested uutils commands",
    )?;
    Ok(Some(&next.tools))
}

fn links(
    folder: &Path,
    available: &BTreeSet<String>,
    selected: Option<&BTreeSet<String>>,
    busybox: &str,
) -> io::Result<()> {
    fs::DirBuilder::new().mode(0o700).create(folder)?;
    for name in available
        .iter()
        .map(String::as_str)
        // A newly reviewed uutils applet may also be a standard BusyBox
        // fallback (for example uptime). Choose the target exactly once.
        .chain(
            EXTRAS
                .iter()
                .copied()
                .filter(|name| !available.contains(*name)),
        )
    {
        require(
            !name.is_empty()
                && name
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit()),
            "invalid applet name",
        )?;
        let link = folder.join(name);
        if selected.is_some_and(|tools| tools.contains(name)) {
            let item = Path::new(APPLETS).join(name);
            require(
                fs::read_link(&item)? == Path::new("coreutils"),
                "unexpected uutils executable",
            )?;
            symlink(item, link)?;
        } else if busybox.lines().any(|tool| name == tool) {
            symlink(BUSYBOX, link)?;
        }
    }
    Ok(())
}

pub(super) fn exit_code(status: ExitStatus) -> i32 {
    status
        .code()
        .unwrap_or_else(|| 128 + status.signal().unwrap_or(1))
}

pub(super) fn start(base: &Project, next: &Project, draft: &Draft) -> io::Result<ExitStatus> {
    let selected = selection(
        base,
        next,
        Path::new("/run/safe-profile").try_exists()?,
        Path::new("/run/nx-busybox").try_exists()?,
    )?;
    require(
        fs::read_to_string("/proc/self/status")?
            .lines()
            .any(|line| line == "NoNewPrivs:\t1"),
        "expected the unprivileged user session",
    )?;
    if selected.is_some() {
        let binary = Path::new(APPLETS).join("coreutils").symlink_metadata()?;
        require(
            binary.is_file() && binary.uid() == 0 && binary.mode() & 0o6022 == 0,
            "unexpected coreutils installation",
        )?;
    }
    let listing = Command::new(BUSYBOX)
        .arg("--list")
        .env_clear()
        .stdin(Stdio::null())
        .output()?;
    require(listing.status.success(), "cannot list BusyBox applets")?;
    let busybox = String::from_utf8(listing.stdout).map_err(io::Error::other)?;
    links(&draft.0.join("bin"), &base.tools, selected, &busybox)?;
    let session = Path::new(SESSION);
    let user = session_line(session, "user")?;
    require(
        !user.contains('/') && user != "." && user != "..",
        "invalid login",
    )?;
    let locale = session_line(session, "locale")?;
    let interactive = io::stdin().is_terminal();
    if interactive {
        reportln!(
            "Temporary shell  /  {} uutils commands  /  BusyBox fallback",
            selected.map_or(0, BTreeSet::len)
        );
        reportln!("Only PATH is temporary. File changes persist. Type exit to return.");
    }
    #[cfg(brush_shell)]
    let (path, program) = (login_shell()?, shell_program);
    #[cfg(not(brush_shell))]
    let (path, program) = ("/bin/sh", Command::new);
    program(path)
        .arg(if interactive { "-i" } else { "-s" })
        .env_clear()
        .env("USER", &user)
        .env("LOGNAME", &user)
        .env("HOME", format!("/home/{user}"))
        .env("SHELL", path)
        .env("LANG", &locale)
        .env("LC_ALL", &locale)
        .env("LOCPATH", "/lib/foot/locale")
        .env(
            "TERM",
            std::env::var_os("TERM").unwrap_or_else(|| "linux".into()),
        )
        .env("TERMINFO", "/usr/share/terminfo")
        .env("XDG_RUNTIME_DIR", "/run/user/1000")
        .env("HISTFILE", "/dev/null")
        .env("PS1", "tools> ")
        .env("PATH", format!("{}:/bin", draft.path("bin")))
        .status()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::ExitStatus;

    fn project(backend: &str, names: &[&str]) -> Project {
        let mut project = Project::default();
        project.values.insert("utilities", backend.into());
        project
            .tools
            .extend(names.iter().map(|name| name.to_string()));
        project
    }

    #[test]
    fn only_a_subset_and_no_override_in_recovery() {
        let image = project("uutils", &["cat", "ls"]);
        let edited = project("uutils", &["cat"]);
        assert_eq!(
            selection(&image, &edited, false, true).unwrap(),
            Some(&edited.tools)
        );
        assert!(selection(&image, &edited, true, false).is_err());
        for other in [project("uutils", &[]), project("uutils", &["cat", "id"])] {
            assert!(selection(&image, &other, false, false).is_err());
        }
        let inherited = project("(wizard)", &["cat"]);
        for (safe, bb) in [(true, false), (false, true), (true, true)] {
            assert!(selection(&image, &inherited, safe, bb).unwrap().is_none());
        }
        assert!(selection(&image, &inherited, false, false)
            .unwrap()
            .is_some());
        assert!(selection(&image, &project("busybox", &["cat"]), true, true)
            .unwrap()
            .is_none());
    }

    #[test]
    fn fixed_busybox_links_only() {
        let draft = Draft::create(&std::env::temp_dir()).unwrap();
        let dir = draft.0.join("links");
        let image = project("busybox", &["ls", "cat", "dir"]);
        links(&dir, &image.tools, None, "ls\ncat\nawk\nsh\n").unwrap();
        for name in ["ls", "cat", "awk"] {
            assert_eq!(fs::read_link(dir.join(name)).unwrap(), Path::new(BUSYBOX));
        }
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 3);
        assert!(links(
            &draft.0.join("bad"),
            &BTreeSet::from(["../sh".into()]),
            None,
            "../sh\n"
        )
        .is_err());
    }

    #[test]
    fn fallback_also_in_image_has_one_link() {
        let draft = Draft::create(&std::env::temp_dir()).unwrap();
        let image = project("busybox", &["uptime"]);
        let empty = BTreeSet::new();
        for (index, selected) in [None, Some(&empty)].into_iter().enumerate() {
            let path = draft.0.join(format!("links{index}"));
            links(&path, &image.tools, selected, "uptime\n").unwrap();
            assert_eq!(
                fs::read_link(path.join("uptime")).unwrap(),
                Path::new(BUSYBOX)
            );
            assert_eq!(fs::read_dir(&path).unwrap().count(), 1);
            assert!(links(&path, &image.tools, selected, "uptime\n").is_err());
        }
    }

    #[test]
    fn shell_status_is_preserved() {
        assert_eq!(exit_code(ExitStatus::from_raw(37 << 8)), 37);
        assert_eq!(exit_code(ExitStatus::from_raw(15)), 143);
    }
}

#[cfg(brush_shell)]
pub(super) fn login_shell() -> io::Result<&'static str> {
    Ok(if Path::new("/run/safe-profile").try_exists()? {
        "/bin/sh"
    } else {
        "/bin/brush"
    })
}

#[cfg(brush_shell)]
fn shell_program(path: &str) -> Command {
    let mut command = Command::new(path);
    // A PATH preview must not run console logout hooks or ~/.brushrc.
    if path == "/bin/brush" {
        command.args(["--no-config", "--noprofile", "--norc"]);
    }
    command
}
