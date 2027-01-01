//! Joint Nith service and nit package changes for the console system and user profiles.
// A closed pager must not interrupt a package or service switch. Evaluate
// every argument (including calls to nit/nith) even after a write failure.
// Other output failures are reported after the transaction has settled.
static OUTPUT_ERROR: std::sync::OnceLock<std::io::Error> = std::sync::OnceLock::new();

fn write_report(out: &mut impl Write, args: std::fmt::Arguments<'_>) -> io::Result<()> {
    match out.write_fmt(args).and_then(|_| out.flush()) {
        Err(err) if err.kind() == io::ErrorKind::BrokenPipe => Ok(()),
        result => result,
    }
}

fn report_output(args: std::fmt::Arguments<'_>) {
    if let Err(error) = write_report(&mut io::stdout().lock(), args) {
        let _ = OUTPUT_ERROR.set(error);
    }
}

macro_rules! report {
    ($($arg:tt)*) => { $crate::report_output(format_args!($($arg)*)) };
}

macro_rules! reportln {
    ($($arg:tt)*) => { report!("{}\n", format_args!($($arg)*)) };
}

#[cfg(all(installed, user_profile))]
#[path = "../console_install/defaults.rs"]
mod defaults;
#[cfg(project_export)]
mod export;
#[cfg(all(installed, user_profile))]
mod installed;
#[cfg(all(installed, user_profile))]
#[path = "../network/ipv4.rs"]
mod ipv4;
mod journal;
#[cfg(user_profile)]
mod programs;
#[cfg(all(installed, user_profile))]
#[path = "../console_install/raw_mode.rs"]
mod raw_mode;
#[cfg(user_profile)]
mod requests;
mod source;
#[cfg(all(installed, user_profile))]
#[path = "../console_install/terminal.rs"]
#[allow(dead_code)]
mod terminal;
use journal::{History, Journal, Pair, Target};
use source::bytes;
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::unix::fs::DirBuilderExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::OnceLock;

// One CLI invocation holds one directory lock. Pass the same open file
// description to helpers so that a surviving helper excludes recovery too.
static WRITER: OnceLock<File> = OnceLock::new();

// A user client and a system client share one transaction implementation.
// Their entry files, authority and control sockets are fixed at build time.
#[cfg(all(user_profile, project_export))]
compile_error!("user profiles cannot export a system project");
#[cfg_attr(user_profile, path = "user.rs")]
mod context;
use context::*;

fn require(ok: bool, why: &str) -> io::Result<()> {
    if ok {
        Ok(())
    } else {
        Err(io::Error::other(why.to_string()))
    }
}

fn command(program: &str, args: &[&str]) -> io::Result<String> {
    command_output(program, args, true)
}

fn command_output(program: &str, args: &[&str], diagnostics: bool) -> io::Result<String> {
    let guard = WRITER
        .get()
        .ok_or_else(|| io::Error::other("missing transaction lock"))?;
    let output = Command::new(program)
        .stdin(Stdio::from(guard.try_clone()?))
        .args(args)
        .env("NIT_OFFLINE_ROOT", PACKAGES)
        .env("NIT_COORDINATED", "1")
        .output()?;
    // In a fault-injection build, leave both journals intact when the
    // transaction client exits at an internal activation checkpoint.
    #[cfg(test_interrupts)]
    if program == "/bin/nith" && output.status.code() == Some(86) {
        checkpoint("nith");
    }
    // A missing diagnostics reader must not mask the helper's exit status.
    if diagnostics && !output.stderr.is_empty() {
        let _ = io::stderr().write_all(&output.stderr);
    }
    require(
        output.status.success(),
        &format!("{program} {} failed", args[0]),
    )?;
    String::from_utf8(output.stdout).map_err(io::Error::other)
}

#[cfg(all(source_profile, any(not(user_profile), installed, project_export)))]
compile_error!("source profiles are restricted to the disposable user lab");

#[cfg(source_profile)]
#[path = "../tests/source/client.rs"]
mod lab;
#[cfg(source_profile)]
use lab::{managed, nit};

#[cfg(not(source_profile))]
fn managed() -> bool {
    Path::new(PACKAGES).join(".nit-offline/managed").is_file()
}

#[cfg(not(source_profile))]
fn nit(args: &[&str]) -> io::Result<String> {
    command("/bin/nit", args)
}
fn nith(args: &[&str]) -> io::Result<String> {
    command("/bin/nith", args)
}

fn link_number(path: &str, prefix: &str) -> io::Result<u64> {
    let link = fs::read_link(path)?;
    let value = link
        .to_str()
        .and_then(|s| s.strip_prefix(prefix))
        .ok_or_else(|| io::Error::other("unexpected generation link"))?;
    journal::number(value)
}

fn current() -> io::Result<Pair> {
    Ok(Pair {
        packages: link_number(&format!("{PACKAGES}/profile"), "profiles/")?,
        graph: link_number(&format!("{SERVICES}/current"), "generations/")?,
    })
}

fn saved(pair: Pair) -> io::Result<Target> {
    Ok(Target {
        plan: bytes(Path::new(&format!(
            "{SERVICES}/generations/{}/plan",
            pair.graph
        )))?,
        lock: bytes(Path::new(&format!(
            "{PACKAGES}/profiles/{}/nit.lock",
            pair.packages
        )))?,
    })
}

struct Draft(PathBuf);
impl Drop for Draft {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

impl Draft {
    fn create(parent: &Path) -> io::Result<Self> {
        // A killed client cannot run Drop. Never use, delete or overwrite a
        // directory left by a previous process with the same numeric PID.
        let pid = std::process::id();
        for index in 0..64 {
            let path = parent.join(format!(".nixith-draft-{pid}-{index}"));
            match fs::DirBuilder::new().mode(0o700).create(&path) {
                Ok(()) => return Ok(Self(path)),
                Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(error) => return Err(error),
            }
        }
        Err(io::Error::other("no free private draft directory"))
    }

    fn snapshot(demo: bool) -> io::Result<Self> {
        // The installed runtime is persistent ext4. Only the journal and
        // committed selections belong there. /tmp is the guest's own tmpfs.
        let parent = if cfg!(installed) { "/tmp" } else { ROOT };
        let draft = Self::create(Path::new(parent))?;
        let source = if demo {
            PathBuf::from(EXAMPLE)
        } else {
            Path::new(PROJECT).join(ENTRY)
        };
        fs::write(draft.0.join(ENTRY), bytes(&source)?)?;
        fs::write(draft.0.join("catalog.lock"), bytes(Path::new(CATALOG))?)?;
        #[cfg(not(user_profile))]
        context::extra_inputs(&draft)?;
        Ok(draft)
    }

    fn prepare(demo: bool) -> io::Result<Self> {
        let draft = Self::snapshot(demo)?;
        context::compile(&draft)?;
        Ok(draft)
    }

    fn edit_source(args: &[String]) -> io::Result<()> {
        let draft = Self::snapshot(false)?;
        let staged = draft.0.join(ENTRY);
        let before = bytes(&staged)?;
        let file = draft.path(ENTRY);
        let action = args[0].as_str();
        let autostart = matches!(action, "enable" | "disable");
        let mut command = if autostart {
            vec!["autostart"]
        } else {
            EDIT.to_vec()
        };
        command.push(&file);
        #[cfg(user_profile)]
        let action = if action == "request" { "add" } else { action };
        command.push(action);
        command.extend(args[1..].iter().map(String::as_str));
        let next = nith(&command)?;
        require(
            !next.is_empty() && next.len() <= journal::MAX,
            "invalid Rune rewrite",
        )?;
        fs::write(&staged, &next)?;
        #[cfg(user_profile)]
        // Service arguments are unit names, never package requests. Require
        // a complete, locally buildable draft before editing the boot graph.
        let missing = if autostart {
            Vec::new()
        } else {
            requests::edit(&draft, args)?
        };
        #[cfg(user_profile)]
        let queued = !missing.is_empty();
        #[cfg(not(user_profile))]
        let queued = false;
        if !queued {
            context::compile(&draft)?;
            draft.plan()?;
        }
        // Never overwrite unrelated changes made during parsing or planning.
        let project = Path::new(PROJECT);
        #[cfg(not(user_profile))]
        require(
            context::unchanged(&draft)?,
            "project inputs changed during validation, try again",
        )?;
        draft.check_catalog()?;
        if source::replace(&project.join(ENTRY), &before, next.as_bytes())? {
            if queued {
                #[cfg(user_profile)]
                requests::report(&missing);
            } else {
                reportln!("Draft updated. Review with arven plan, then run arven apply.");
            }
        } else {
            reportln!("Draft unchanged.");
        }
        Ok(())
    }

    fn check_catalog(&self) -> io::Result<()> {
        require(
            bytes(Path::new(CATALOG))? == bytes(&self.0.join("catalog.lock"))?,
            "project inputs changed during validation, try again",
        )
    }

    fn path(&self, name: &str) -> String {
        self.0.join(name).display().to_string()
    }

    fn plan(&self) -> io::Result<String> {
        self.plan_output(true)
    }

    fn plan_output(&self, diagnostics: bool) -> io::Result<String> {
        let packages = ["plan", &self.path("export/nit.lock")];
        let graph = [
            "plan",
            "--socket",
            &format!("{SERVICES}/ctl"),
            &self.path(ACTIVE),
        ];
        let (packages, graph) = if diagnostics {
            (nit(&packages)?, nith(&graph)?)
        } else {
            (
                command_output("/bin/nit", &packages, false)?,
                command_output("/bin/nith", &graph, false)?,
            )
        };
        if diagnostics {
            report!("{packages}{graph}");
        }
        #[cfg(not(user_profile))]
        require(
            !graph
                .lines()
                .any(|s| matches!(s, "stop console" | "stop verify-package")),
            "refusing to stop the console or its startup check",
        )?;
        let first = graph
            .lines()
            .next()
            .unwrap_or("")
            .split_whitespace()
            .collect::<Vec<_>>();
        match first.as_slice() {
            ["revision", rev, scope] if scope.starts_with(SCOPE) => Ok(rev.to_string()),
            _ => Err(io::Error::other(
                "unexpected ninit manager for this profile",
            )),
        }
    }

    fn target(&self) -> io::Result<Target> {
        Ok(Target {
            plan: bytes(&self.0.join("export/services/plan"))?,
            lock: bytes(&self.0.join("export/nit.lock"))?,
        })
    }
}

fn show(pair: Pair) {
    reportln!(
        "Package generation {}  Service generation {}",
        pair.packages,
        pair.graph
    );
}

fn finish(history: History, target: &Target) -> io::Result<()> {
    let now = current()?;
    require(
        saved(now)? == *target,
        "selected pair does not match the transaction",
    )?;
    require(
        !Path::new(SERVICES).join("transaction").try_exists()?,
        "nith transaction is still pending",
    )?;
    Journal::save(Path::new(ROOT), history.commit(now), None)?;
    show(now);
    Ok(())
}

fn recover(record: Journal) -> io::Result<()> {
    let Some(target) = record.pending else {
        require(
            current()? == record.history.selected,
            "unexpected external selection change",
        )?;
        require(
            !Path::new(SERVICES).join("transaction").try_exists()?,
            "unexpected external nith transaction",
        )?;
        reportln!("no pending change");
        return Ok(());
    };
    let old = record.history.selected;
    let now = current()?;
    let pending = Path::new(SERVICES).join("transaction");
    if pending.try_exists()? {
        // Nith will restore its origin during recovery. The old services can
        // depend on /profile/bin, including programs removed by the new plan.
        // Confirm this is our journal before changing either selection.
        let mut line = String::new();
        use std::io::{BufRead, BufReader, Read};
        BufReader::new(File::open(&pending)?.take(128)).read_line(&mut line)?;
        let fields = line.trim_end_matches('\n').split('\t').collect::<Vec<_>>();
        let ["nith-transaction-1", from, to] = fields.as_slice() else {
            return Err(io::Error::other("unrecognised pending ninit transaction"));
        };
        let next = journal::number(to)?;
        require(
            journal::number(from)? == old.graph
                && (now.graph == old.graph || now.graph == next)
                && saved(Pair { graph: next, ..now })?.plan == target.plan,
            "unexpected pending ninit transaction, journal retained",
        )?;
        restore_packages(old, now, &target)?;
        nith(&["recover", "--state", SERVICES])?;
        require(
            current()? == old,
            "did not restore the expected ninit generation",
        )?;
    } else if now.graph != old.graph {
        // The graph was committed before the client stopped. Only accept the
        // exact two payloads that were recorded before either switch.
        require(
            saved(now)? == target,
            "unexpected graph or package change, journal retained",
        )?;
        nit(&["verify"])?;
        finish(record.history, &target)?;
        reportln!("finished committed change");
        return Ok(());
    } else {
        restore_packages(old, now, &target)?;
    }
    require(current()? == old, "failed to restore the previous pair")?;
    Journal::save(Path::new(ROOT), record.history, None)?;
    show(old);
    reportln!("restored previous selections");
    Ok(())
}

fn restore_packages(old: Pair, now: Pair, target: &Target) -> io::Result<()> {
    if now.packages != old.packages {
        require(
            saved(now)?.lock == target.lock,
            "unexpected package change, journal retained",
        )?;
        nit(&["switch", &old.packages.to_string()])?;
    }
    Ok(())
}

#[cfg(test_interrupts)]
fn checkpoint(phase: &str) {
    if std::env::var("NIXITH_INTERRUPT").as_deref() == Ok(phase) {
        std::process::exit(86);
    }
}
#[cfg(not(test_interrupts))]
fn checkpoint(_: &str) {}

fn change(history: History, draft: Option<(&Draft, &str)>) -> io::Result<()> {
    let root = Path::new(ROOT);
    let target = match draft {
        Some((d, _)) => d.target()?,
        None => {
            require(
                history.previous != history.selected,
                "no previous successful pair",
            )?;
            if history.previous.graph != history.selected.graph {
                let log = fs::read_to_string(Path::new(SERVICES).join("last"))?;
                let expected = format!(
                    "nith-transaction-1\t{}\t{}",
                    history.previous.graph, history.selected.graph
                );
                require(
                    log.lines().next() == Some(expected.as_str()),
                    "the ninit rollback journal no longer matches this pair",
                )?;
            }
            saved(history.previous)?
        }
    };
    Journal::save(root, history, Some(&target))?;
    checkpoint("begin");
    let result = (|| {
        if let Some((d, _)) = draft {
            report!("nit {}", nit(&["select", &d.path("export/nit.lock")])?);
        } else if history.previous.packages != history.selected.packages {
            report!(
                "nit {}",
                nit(&["switch", &history.previous.packages.to_string()])?
            );
        } else {
            nit(&["verify"])?;
        }
        checkpoint("packages");
        if let Some((d, revision)) = draft {
            report!(
                "ninit {}",
                nith(&[
                    "apply",
                    "--state",
                    SERVICES,
                    "--if-revision",
                    revision,
                    &d.path(ACTIVE)
                ])?
            );
        } else if history.previous.graph != history.selected.graph {
            report!("ninit {}", nith(&["rollback", "--state", SERVICES])?);
        }
        checkpoint("services");
        finish(history, &target)
    })();
    if let Err(error) = result {
        recover(Journal::read(root)?).map_err(|other| {
            io::Error::other(format!(
                "{error}, recovery failed: {other}. Keep the journal and use arven recover"
            ))
        })?;
        return Err(error);
    }
    Ok(())
}

fn lock_profile(root: &Path) -> io::Result<()> {
    let lock = File::open(root)?;
    lock.try_lock()
        .map_err(|_| io::Error::other("another system change is running"))?;
    WRITER
        .set(lock)
        .map_err(|_| io::Error::other("transaction lock already held"))?;
    Ok(())
}

fn require_idle(record: &Journal) -> io::Result<()> {
    require(
        record.pending.is_none(),
        "pending change, use arven recover",
    )?;
    require(
        current()? == record.history.selected,
        "unexpected external selection change",
    )?;
    require(
        !Path::new(SERVICES).join("transaction").try_exists()?,
        "unexpected external nith transaction",
    )?;
    Ok(())
}

fn run() -> io::Result<()> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let action = args.first().map(String::as_str).unwrap_or("--help");
    if action == "--version" && args.len() == 1 {
        reportln!("Arven Linux {}", include_str!("../../VERSION").trim());
        return Ok(());
    }
    if matches!(action, "--help" | "help" | "-h") {
        reportln!("{HELP}");
        #[cfg(source_profile)]
        {
            reportln!(
                "arven plan|apply --options FILE  Use a signed source selection in this test VM"
            );
            reportln!("arven options         Show verified options of the active source profile");
            reportln!(
                "arven build-lock [--options FILE | --project NAME]  Print the verified build lock"
            );
            reportln!("Add --require-build-lock FILE to plan or apply with --options or --project");
            reportln!(
                "arven save-source NAME  Save this selection in a new ~/sources/NAME project"
            );
            reportln!("arven export-source NAME  Write a verified project to standard output");
            reportln!(
                "arven import-source NAME FILE  Check and save a project without applying it"
            );
            reportln!("arven plan|apply --project NAME  Recheck and reuse a saved source project");
        }
        #[cfg(user_profile)]
        requests::help();
        #[cfg(all(installed, user_profile))]
        reportln!(
            "arven packages [--list]  Choose local packages for your draft or list their states"
        );
        #[cfg(all(installed, user_profile))]
        if Path::new(installed::ENTRY).is_file() {
            reportln!("arven system          Show system defaults and installed settings");
            reportln!("arven system source   Show the read-only Workstation project path");
            reportln!(
                "arven system doctor [--ru]  Check boot and profile without applying changes"
            );
            reportln!(
                "arven system plan [--installed] FILE  Compare with image or installer choices"
            );
            reportln!("arven system diff OLD NEW  Compare two Workstation projects");
            reportln!("arven system shell FILE  Try the selected utilities in a temporary shell");
            reportln!("arven system tools FILE  Preview adopting the image's uutils selection");
            reportln!(
                "arven system tools --use-image FILE [--include-ipv4] NAME  Write an updated copy"
            );
            reportln!("arven system packages FILE  Preview first-login packages against your current selection");
            reportln!(
                "arven system packages --draft FILE  Preview fd, jq and tree in your edited draft"
            );
            reportln!("arven system packages --stage FILE  Update only those draft choices, without applying");
            reportln!("arven system save [--installed] NAME  Create ~/NAME with image or installed defaults");
            reportln!("arven system save --draft NAME  Save installed settings with fd, jq and tree from your draft");
            reportln!("arven system save --draft --all NAME  Export all eight selectable programs from your draft");
            reportln!(
                "arven system packages --draft --all FILE  Preview all eight choices in your draft"
            );
            reportln!("arven system packages --stage --all FILE  Replace all eight choices in the draft only");
            reportln!("  Add --include-ipv4 before NAME with --installed or --draft to export static IPv4 settings");
        }
        #[cfg(project_export)]
        export::help();
        if Path::new(EXAMPLE).is_file() {
            reportln!("Try arven plan demo, arven apply demo, cat {REPORT}.");
        }
        return Ok(());
    }
    let boot_flag = if cfg!(installed) {
        "nixith.system=1"
    } else {
        "nixith.test=1"
    };
    require(
        fs::read_to_string("/proc/cmdline")?
            .split_whitespace()
            .any(|s| s == boot_flag)
            && fs::read_to_string("/proc/1/comm")?.trim() == "ninit",
        GUARD,
    )?;
    // Inspecting the boot project must still work during personal profile recovery.
    #[cfg(all(installed, user_profile))]
    if action == "system" {
        context::check_identity()?;
        return installed::run(&args[1..]);
    }
    require(managed(), GUARD)?;
    #[cfg(user_profile)]
    context::check_session()?;
    let allows_demo = matches!(action, "apply" | "plan");
    #[cfg(project_export)]
    let allows_demo = allows_demo || action == "export";
    let editing = matches!(action, "add" | "remove" | "enable" | "disable");
    #[cfg(user_profile)]
    let editing = editing || matches!(action, "request" | "forget");
    #[cfg(source_profile)]
    let source_request = lab::request(&args);
    #[cfg(source_profile)]
    let options = source_request.is_some();
    #[cfg(not(source_profile))]
    let options = false;
    require(
        if action == "why" {
            args.len() == 2 && !args[1].starts_with('-')
                || args.len() == 3 && args[1] == "--draft" && !args[2].starts_with('-')
        } else if action == "ps" {
            args.len() == 1 || args.len() == 2 && !args[1].starts_with('-')
        } else if cfg!(all(installed, user_profile)) && action == "packages" {
            args.len() == 1 || args.len() == 2 && args[1] == "--list"
        } else if cfg!(source_profile) && matches!(action, "save-source" | "export-source") {
            args.len() == 2
        } else if cfg!(source_profile) && action == "import-source" {
            args.len() == 3
        } else if editing {
            (2..=129).contains(&args.len())
        } else {
            options || args.len() == 1 || (args.len() == 2 && allows_demo && args[1] == "demo")
        },
        "try arven --help",
    )?;
    let source = Path::new(PROJECT).join(ENTRY);
    if action == "source" {
        reportln!("{}", source.display());
        return Ok(());
    }
    if action == "ps" {
        // Observations must also work while a writer is applying a change.
        let status = Command::new("/bin/nith")
            .args(["ps", "--socket", &format!("{SERVICES}/ctl")])
            .args(&args[1..])
            .stdin(Stdio::null())
            .status()?;
        return require(status.success(), "could not read service processes");
    }
    let root = Path::new(ROOT);
    lock_profile(root)?;
    if action == "edit" {
        bytes(&source)?;
        let status = Command::new("/bin/busybox")
            .arg("vi")
            .arg(source)
            .status()?;
        return require(status.success(), "editor failed");
    }
    let record = Journal::read(root)?;
    if action == "recover" {
        return recover(record);
    }
    let history = record.history;
    if action == "status" {
        show(current()?);
        if record.pending.is_some() {
            reportln!("pending change, use arven recover");
        }
        report!(
            "{}",
            nit(&["list", "--lock", &format!("{PACKAGES}/profile/nit.lock")])?
        );
        report!("{}", command("/bin/svc", &["list"])?);
        return Ok(());
    }
    #[cfg(all(installed, user_profile))]
    if action == "packages" {
        return installed::choose_packages(record, args.len() == 2);
    }
    require_idle(&record)?;
    match action {
        #[cfg(source_profile)]
        "options" => report!("{}", lab::options(history.selected)?),
        #[cfg(source_profile)]
        "save-source" => {
            lab::save_source(&args[1], history.selected)?;
            reportln!("Saved {PROJECT}/sources/{}", args[1]);
        }
        #[cfg(source_profile)]
        "build-lock" | "export-source" => {
            // The output itself is the requested file. Unlike a status
            // message, losing its reader early is a failed export.
            let data = if action == "build-lock" {
                lab::build_lock(history.selected, source_request)?
            } else {
                lab::export_source(&args[1])?
            };
            let mut out = io::stdout().lock();
            out.write_all(&data)?;
            out.flush()?;
        }
        #[cfg(source_profile)]
        "import-source" => {
            lab::import_source(&args[1], Path::new(&args[2]))?;
            reportln!("Imported {PROJECT}/sources/{}", args[1]);
        }
        "why" => {
            // Use the selected generation even if the draft has been edited or
            // removed. Compile a private snapshot only for an explicit --draft.
            let name = args.last().unwrap();
            let explanation = if args.len() == 3 {
                let draft = Draft::prepare(false)?;
                nith(&[
                    "why",
                    "--compiled",
                    &draft.path("export/services/plan"),
                    name,
                ])?
            } else {
                let plan = format!("{SERVICES}/generations/{}/plan", history.selected.graph);
                nith(&["why", "--compiled", &plan, name])?
            };
            report!("{explanation}");
        }
        #[cfg(user_profile)]
        "requests" => requests::show(&Draft::snapshot(false)?)?,
        _ if editing => Draft::edit_source(&args)?,
        "plan" | "apply" => {
            let demo = args.len() == 2;
            require(
                !demo || Path::new(EXAMPLE).is_file(),
                "demo is available in the bundled project",
            )?;
            #[cfg(source_profile)]
            let draft = match source_request {
                Some(request) => request.prepare()?,
                None => Draft::prepare(demo)?,
            };
            #[cfg(not(source_profile))]
            let draft = Draft::prepare(demo)?;
            let revision = draft.plan()?;
            if action == "apply" {
                change(history, Some((&draft, &revision)))?;
            }
        }
        #[cfg(project_export)]
        "export" => export::queue(history.selected, args.len() == 2)?,
        "rollback" => change(history, None)?,
        _ => return Err(io::Error::other("try arven --help")),
    }
    Ok(())
}

#[cfg(test)]
mod draft_tests {
    use super::*;
    use std::os::unix::fs::{symlink, PermissionsExt};

    #[test]
    fn closing_a_reader_is_not_a_transaction_failure() {
        use std::os::unix::net::UnixStream;
        let (mut output, reader) = UnixStream::pair().unwrap();
        drop(reader);
        write_report(&mut output, format_args!("generation {}\n", 12)).unwrap();
        let mut bytes = vec![];
        write_report(&mut bytes, format_args!("generation {}\n", 12)).unwrap();
        assert_eq!(bytes, b"generation 12\n");
    }

    #[test]
    fn output_errors_other_than_a_closed_pipe_are_preserved() {
        let mut bytes = [0; 2];
        let error = write_report(&mut bytes.as_mut_slice(), format_args!("report")).unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::WriteZero);
    }

    #[test]
    fn private_draft_skips_stale_entries_and_removes_only_its_own_tree() {
        let parent = Draft::create(&std::env::temp_dir()).unwrap();
        let entry = |n| {
            parent
                .0
                .join(format!(".nixith-draft-{}-{n}", std::process::id()))
        };
        fs::create_dir(entry(0)).unwrap();
        fs::write(entry(0).join("retained"), b"mine").unwrap();
        symlink(entry(0), entry(1)).unwrap();
        {
            let fresh = Draft::create(&parent.0).unwrap();
            assert_eq!(fresh.0, entry(2));
            assert_eq!(
                fs::metadata(&fresh.0).unwrap().permissions().mode() & 0o777,
                0o700
            );
            fs::write(fresh.0.join("temp"), b"new").unwrap();
        }
        assert!(!entry(2).exists());
        assert_eq!(fs::read(entry(0).join("retained")).unwrap(), b"mine");
        assert_eq!(fs::read_link(entry(1)).unwrap(), entry(0));
        for n in 2..64 {
            fs::write(entry(n), b"keep").unwrap();
        }
        assert!(Draft::create(&parent.0).is_err());
        assert_eq!(fs::read_dir(&parent.0).unwrap().count(), 64);
    }
}

fn main() -> std::process::ExitCode {
    match (run(), OUTPUT_ERROR.get()) {
        (Ok(()), None) => std::process::ExitCode::SUCCESS,
        (Ok(()), Some(error)) => {
            let _ = writeln!(
                io::stderr(),
                "arven: output failed after completion: {error}"
            );
            std::process::ExitCode::FAILURE
        }
        (Err(e), _) => {
            let _ = writeln!(io::stderr(), "arven: {e}");
            std::process::ExitCode::FAILURE
        }
    }
}
