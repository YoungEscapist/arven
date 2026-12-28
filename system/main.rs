//! Joint Nith service and nit package changes in a disposable development VM.
#[cfg(project_export)]
mod export;
mod journal;
mod source;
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

const ROOT: &str = "/run/nixith-system";
const PACKAGES: &str = "/var/lib/nit";
const SERVICES: &str = "/run/nith";
const PROJECT: &str = "/etc/nixith/source";
const HELP: &str = "\
nixith source        Show the system.nith path
nixith edit          Edit the project in vi
nixith add NAME...   Select packages in system.nith, then review and apply
nixith remove NAME...  Move packages to optional in system.nith
nixith status        Show active packages and services
nixith plan          Check the proposed package and service changes
nixith apply         Apply a checked project to this VM
nixith rollback      Return both selections to the previous successful pair
nixith recover       Resolve an interrupted change
This is a root VM in RAM. Type off to shut down.";

fn require(ok: bool, why: &str) -> io::Result<()> {
    if ok {
        Ok(())
    } else {
        Err(io::Error::other(why.to_string()))
    }
}

fn command(program: &str, args: &[&str]) -> io::Result<String> {
    let guard = WRITER
        .get()
        .ok_or_else(|| io::Error::other("missing transaction lock"))?;
    let output = Command::new(program)
        .stdin(Stdio::from(guard.try_clone()?))
        .args(args)
        .env("NIT_OFFLINE_ROOT", PACKAGES)
        .env("NIT_COORDINATED", "1")
        .output()?;
    io::stderr().write_all(&output.stderr)?;
    require(
        output.status.success(),
        &format!("{program} {} failed", args[0]),
    )?;
    String::from_utf8(output.stdout).map_err(io::Error::other)
}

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
        packages: link_number("/var/lib/nit/profile", "profiles/")?,
        graph: link_number("/run/nith/current", "generations/")?,
    })
}

fn saved(pair: Pair) -> io::Result<Target> {
    Ok(Target {
        plan: bytes(Path::new(&format!(
            "/run/nith/generations/{}/plan",
            pair.graph
        )))?,
        lock: bytes(Path::new(&format!(
            "/var/lib/nit/profiles/{}/nit.lock",
            pair.packages
        )))?,
    })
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

struct Draft(PathBuf);
impl Drop for Draft {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

impl Draft {
    fn snapshot(demo: bool) -> io::Result<Self> {
        let folder = Path::new(ROOT).join(format!("draft-{}", std::process::id()));
        fs::DirBuilder::new().mode(0o700).create(&folder)?;
        let draft = Self(folder);
        let source = Path::new(PROJECT);
        let file = if demo { "report.nith" } else { "system.nith" };
        fs::write(draft.0.join("system.nith"), bytes(&source.join(file))?)?;
        fs::write(
            draft.0.join("catalog.lock"),
            bytes(&source.join("catalog.lock"))?,
        )?;
        fs::create_dir(draft.0.join("etc"))?;
        for name in ["os-release", "passwd", "group", "motd", "hosts"] {
            fs::write(
                draft.0.join("etc").join(name),
                bytes(&source.join("etc").join(name))?,
            )?;
        }
        Ok(draft)
    }

    fn prepare(demo: bool) -> io::Result<Self> {
        let draft = Self::snapshot(demo)?;
        draft.compile()?;
        Ok(draft)
    }

    fn compile(&self) -> io::Result<()> {
        let export = self.path("export");
        nith(&["system", &self.path("system.nith"), &export])?;
        let boot = Path::new("/run/boot-config");
        let dir = Path::new(&export);
        require(
            settings(&dir.join("settings"))? == settings(&boot.join("settings"))?
                && same_files(&dir.join("etc"), &boot.join("etc"))?,
            "use nixith-vm apply on the host for changes outside packages and services",
        )?;
        Ok(())
    }

    fn edit_packages(args: &[String]) -> io::Result<()> {
        let draft = Self::snapshot(false)?;
        let staged = draft.0.join("system.nith");
        let before = bytes(&staged)?;
        let file = draft.path("system.nith");
        let mut command = vec!["packages", &file];
        command.extend(args.iter().map(String::as_str));
        let next = nith(&command)?;
        require(
            !next.is_empty() && next.len() <= journal::MAX,
            "invalid Nith rewrite",
        )?;
        fs::write(&staged, &next)?;
        draft.compile()?;
        draft.plan()?;
        // Never overwrite unrelated changes made during parsing or planning.
        let project = Path::new(PROJECT);
        require(
            bytes(&project.join("catalog.lock"))? == bytes(&draft.0.join("catalog.lock"))?
                && same_files(&project.join("etc"), &draft.0.join("etc"))?,
            "project inputs changed during validation, try again",
        )?;
        if source::replace(&project.join("system.nith"), &before, next.as_bytes())? {
            println!("Draft updated. Review with nixith plan, then run nixith apply.");
        } else {
            println!("Draft unchanged.");
        }
        Ok(())
    }

    fn path(&self, name: &str) -> String {
        self.0.join(name).display().to_string()
    }

    fn plan(&self) -> io::Result<String> {
        let packages = nit(&["plan", &self.path("export/nit.lock")])?;
        let graph = nith(&[
            "plan",
            "--socket",
            "/run/nith/ctl",
            &self.path("system.nith"),
        ])?;
        print!("{packages}{graph}");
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
            ["revision", rev, scope] if scope.starts_with("sandbox@") => Ok(rev.to_string()),
            _ => Err(io::Error::other("expected an isolated ninit snapshot")),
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
    println!(
        "Package generation {}  Service generation {}",
        pair.packages, pair.graph
    );
}

fn finish(history: History, target: &Target) -> io::Result<()> {
    let now = current()?;
    require(
        saved(now)? == *target,
        "selected pair does not match the transaction",
    )?;
    require(
        !Path::new("/run/nith/transaction").try_exists()?,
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
            !Path::new("/run/nith/transaction").try_exists()?,
            "unexpected external nith transaction",
        )?;
        println!("no pending change");
        return Ok(());
    };
    let old = record.history.selected;
    let now = current()?;
    let pending = Path::new("/run/nith/transaction");
    if pending.try_exists()? {
        // Nith will restore its origin during recovery. The old services can
        // depend on /profile/bin, including programs removed by the new plan.
        // Confirm this is our journal before changing either selection.
        let mut line = String::new();
        use std::io::{BufRead, BufReader, Read};
        BufReader::new(File::open(pending)?.take(128)).read_line(&mut line)?;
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
        println!("finished committed change");
        return Ok(());
    } else {
        restore_packages(old, now, &target)?;
    }
    require(current()? == old, "failed to restore the previous pair")?;
    Journal::save(Path::new(ROOT), record.history, None)?;
    show(old);
    println!("restored previous selections");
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
                let log = fs::read_to_string("/run/nith/last")?;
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
            print!("nit {}", nit(&["select", &d.path("export/nit.lock")])?);
        } else if history.previous.packages != history.selected.packages {
            print!(
                "nit {}",
                nit(&["switch", &history.previous.packages.to_string()])?
            );
        } else {
            nit(&["verify"])?;
        }
        checkpoint("packages");
        if let Some((d, revision)) = draft {
            print!(
                "ninit {}",
                nith(&[
                    "apply",
                    "--state",
                    SERVICES,
                    "--if-revision",
                    revision,
                    &d.path("system.nith")
                ])?
            );
        } else if history.previous.graph != history.selected.graph {
            print!("ninit {}", nith(&["rollback", "--state", SERVICES])?);
        }
        checkpoint("services");
        finish(history, &target)
    })();
    if let Err(error) = result {
        recover(Journal::read(root)?).map_err(|other| {
            io::Error::other(format!(
                "{error}, recovery failed: {other}. Keep the journal and use nixith recover"
            ))
        })?;
        return Err(error);
    }
    Ok(())
}

fn run() -> io::Result<()> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let action = args.first().map(String::as_str).unwrap_or("--help");
    if matches!(action, "--help" | "help" | "-h") {
        println!("{HELP}");
        #[cfg(project_export)]
        export::help();
        if Path::new(PROJECT).join("report.nith").is_file() {
            println!("Try nixith plan demo, nixith apply demo, cat /run/report.log.");
        }
        return Ok(());
    }
    require(
        fs::read_to_string("/proc/cmdline")?
            .split_whitespace()
            .any(|s| s == "nixith.test=1")
            && fs::read_to_string("/proc/1/comm")?.trim() == "ninit"
            && Path::new("/var/lib/nit/.nit-offline/managed").is_file(),
        "run inside preview system only",
    )?;
    let allows_demo = matches!(action, "apply" | "plan");
    #[cfg(project_export)]
    let allows_demo = allows_demo || action == "export";
    let editing_packages = matches!(action, "add" | "remove");
    require(
        if editing_packages {
            (2..=129).contains(&args.len())
        } else {
            args.len() == 1 || (args.len() == 2 && allows_demo && args[1] == "demo")
        },
        "try nixith --help",
    )?;
    let source = Path::new(PROJECT).join("system.nith");
    if action == "source" {
        println!("{}", source.display());
        return Ok(());
    }
    let root = Path::new(ROOT);
    let lock = File::open(root)?;
    lock.try_lock()
        .map_err(|_| io::Error::other("another system change is running"))?;
    WRITER
        .set(lock)
        .map_err(|_| io::Error::other("transaction lock already held"))?;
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
            println!("pending change, use nixith recover");
        }
        print!("{}", nit(&["list"])?);
        print!("{}", command("/bin/svc", &["list"])?);
        return Ok(());
    }
    require(
        record.pending.is_none(),
        "pending change, use nixith recover",
    )?;
    require(
        current()? == history.selected,
        "unexpected external selection change",
    )?;
    require(
        !Path::new("/run/nith/transaction").try_exists()?,
        "unexpected external nith transaction",
    )?;
    match action {
        "add" | "remove" => Draft::edit_packages(&args)?,
        "plan" | "apply" => {
            let demo = args.len() == 2;
            require(
                !demo || Path::new(PROJECT).join("report.nith").is_file(),
                "demo is available in the bundled preview system project",
            )?;
            let draft = Draft::prepare(demo)?;
            let revision = draft.plan()?;
            if action == "apply" {
                change(history, Some((&draft, &revision)))?;
            }
        }
        #[cfg(project_export)]
        "export" => export::queue(history.selected, args.len() == 2)?,
        "rollback" => change(history, None)?,
        _ => return Err(io::Error::other("try nixith --help")),
    }
    Ok(())
}

fn main() -> std::process::ExitCode {
    match run() {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("nixith: {e}");
            std::process::ExitCode::FAILURE
        }
    }
}
