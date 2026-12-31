//! A single writer journals **intent** before each action. If the controller
//! disappears, the old graph is the only recovery target. No command list is
//! replayed blind, since a reply may have been lost after the effect.
use crate::generations::{self, Controller};
use crate::live::{self, Snapshot};
use crate::plan::Action;
use crate::{state, Unit};
use std::collections::BTreeSet;
use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::path::Path;
use std::time::{Duration, Instant};

const FORMAT: &str = "nith-transaction-1";
const EXTERNAL: &str = "external effects of commands cannot be undone automatically";
const WAIT: Duration = Duration::from_secs(8);

struct Journal {
    file: File,
    old: u64,
    new: u64,
    attempts: usize,
}

fn regular(path: &Path) -> io::Result<bool> {
    match path.symlink_metadata() {
        Ok(m) if m.is_file() => Ok(true),
        Ok(_) => Err(io::Error::other(format!(
            "{} is not a regular file",
            path.display()
        ))),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e),
    }
}

fn header(path: &Path) -> io::Result<(u64, u64)> {
    if !regular(path)? {
        return Err(io::Error::other(format!("no {}", path.display())));
    }
    let mut line = String::new();
    BufReader::new(File::open(path)?.take(128)).read_line(&mut line)?;
    let fields = line
        .strip_suffix('\n')
        .unwrap_or("")
        .split('\t')
        .collect::<Vec<_>>();
    match fields.as_slice() {
        [FORMAT, old, new] => Ok((state::number(old)?, state::number(new)?)),
        _ => Err(io::Error::other("invalid transaction header")),
    }
}

impl Journal {
    fn begin(root: &Path, old: u64, new: u64) -> io::Result<Self> {
        let tmp = root.join(format!(".begin-{}", std::process::id()));
        let mut file = File::create_new(&tmp)?;
        let result = (|| {
            writeln!(file, "{FORMAT}\t{old}\t{new}")?;
            file.sync_all()?;
            // Exclusive publication. Never replace an unrecovered transaction.
            fs::hard_link(&tmp, root.join("transaction"))
        })();
        let _ = fs::remove_file(tmp);
        result?;
        generations::sync(root)?;
        Ok(Self {
            file,
            old,
            new,
            attempts: 0,
        })
    }

    fn resume(root: &Path) -> io::Result<Self> {
        let path = root.join("transaction");
        let (old, new) = header(&path)?;
        let file = File::options().append(true).open(path)?;
        Ok(Self {
            file,
            old,
            new,
            attempts: 0,
        })
    }

    fn log(&mut self, message: &str) -> io::Result<()> {
        writeln!(self.file, "{message}")?;
        self.file.sync_all()
    }

    fn finish(mut self, root: &Path, name: &str) -> io::Result<()> {
        self.log(&format!("finish\t{name}"))?;
        let dst = root.join(name);
        regular(&dst)?;
        fs::rename(root.join("transaction"), dst)?;
        generations::sync(root)
    }
}

// Only build/nith-interrupt contains this test hook. Exiting directly
// deliberately skips any stack unwinding, rollback or normal cleanup.
fn checkpoint(_phase: &str, _number: usize) {
    #[cfg(test_interrupts)]
    if std::env::var("NITH_INTERRUPT").ok() == Some(format!("{_phase}:{_number}")) {
        std::process::exit(86);
    }
}

// Bind every mutating request to the named session as well as the
// observed revision. A path can be replaced between snapshot and action.
fn guarded(snapshot: &Snapshot, command: &str) -> String {
    let request = format!("if {} {command}", snapshot.revision);
    if snapshot.scope.starts_with("user@") {
        format!("{} {request}", snapshot.scope)
    } else {
        request
    }
}

impl Controller<'_> {
    // Reject unsupported limits before stopping services, writing a new
    // generation or touching the journal. PID 1 checks again on activation.
    fn check_limits(&self, snapshot: &Snapshot, units: &[Unit]) -> io::Result<()> {
        if units.iter().any(|u| u.isolation.limited()) {
            let request = guarded(snapshot, "cgroup-check 0 0 0");
            live::exchange(&self.socket, &request, WAIT).map_err(io::Error::other)?;
        }
        Ok(())
    }

    fn settled(&self) -> io::Result<Snapshot> {
        let until = Instant::now() + WAIT;
        loop {
            let snapshot = self.snapshot()?;
            if snapshot.changing.is_none() {
                return Ok(snapshot);
            }
            if Instant::now() >= until {
                return Err(io::Error::other(
                    "manager still changing, retry recovery when settled",
                ));
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    fn reconcile(
        &self,
        journal: &mut Journal,
        mut snapshot: Snapshot,
        target: u64,
        units: &[Unit],
    ) -> io::Result<()> {
        // The live boot set includes wants. Only boot, explicit up holds
        // and their hard requirements must succeed to commit a generation.
        let mut skipped = BTreeSet::new();
        let limit = snapshot.units.len() + units.len() + 1;
        for _ in 0..=limit {
            let steps = snapshot.actions(units).map_err(io::Error::other)?;
            let required = required(&snapshot, units)?;
            let step = steps.into_iter().find(|action| {
                !matches!(action, Action::Start(n) if skipped.contains(n) && !required.contains(n.as_str()))
            });
            let Some(step) = step else {
                if self.check(&snapshot)? != target {
                    return Err(io::Error::other("unexpected active generation"));
                }
                return Ok(());
            };
            let (command, optional) = match &step {
                Action::Rescan => (format!("activate 0 0 0 {target}"), false),
                Action::Stop(n) => (format!("stop 0 0 0 {n}"), false),
                Action::Start(n) => (
                    format!("start-one 0 0 0 {n}"),
                    !required.contains(n.as_str()),
                ),
            };
            let request = guarded(&snapshot, &command);
            journal.log(&format!("intent\t{target}\t{}\t{step}", snapshot.revision))?;
            checkpoint("before", journal.attempts + 1);
            let result = live::exchange(&self.socket, &request, Duration::from_secs(60));
            if matches!(&result, Err(e) if e == "ninit: stale revision") {
                return Err(io::Error::other("stale revision"));
            }
            journal.attempts += 1;
            checkpoint("after", journal.attempts);
            match result {
                Ok(_) => journal.log(&format!("done\t{step}"))?,
                Err(e) if optional && e == "ninit: job failed or cancelled" => {
                    let Action::Start(n) = step else {
                        unreachable!()
                    };
                    eprintln!("nith: optional unit {n} failed");
                    journal.log(&format!("optional-failure\t{n}"))?;
                    skipped.insert(n);
                }
                Err(e) => return Err(io::Error::other(format!("{step}: {e}"))),
            }
            snapshot = self.settled()?;
            self.check(&snapshot)?;
        }
        Err(io::Error::other("graph did not converge"))
    }

    fn restore(&self, mut journal: Journal) -> io::Result<()> {
        let snapshot = self.settled()?;
        let active = self.check(&snapshot)?;
        let origin = journal.old;
        if active != origin && active != journal.new {
            return Err(io::Error::other(
                "current generation is outside the transaction",
            ));
        }
        let units = generations::read(self.root, origin)?;
        self.check_limits(&snapshot, &units)?;
        journal.log(&format!("\nrestore\t{origin}"))?;
        self.reconcile(&mut journal, snapshot, origin, &units)?;
        journal.finish(self.root, "failed")?;
        eprintln!(
            "nith: restored generation {origin}, {EXTERNAL}. See {}/failed",
            self.root.display()
        );
        Ok(())
    }
}

fn required<'a>(snapshot: &Snapshot, units: &'a [Unit]) -> io::Result<BTreeSet<&'a str>> {
    let desired = snapshot.desired(units).map_err(io::Error::other)?;
    let mut required = BTreeSet::new();
    for unit in units.iter().rev() {
        let name = unit.name.as_str();
        if desired.contains(name)
            && (name == "boot"
                || snapshot.holds.get(name) == Some(&true)
                || required.contains(name))
        {
            required.insert(name);
            required.extend(unit.requires.iter().map(String::as_str));
        }
    }
    Ok(required)
}

pub enum Operation {
    Apply(Vec<Unit>),
    Rollback,
    Recover,
}

pub fn run(root: &Path, expected: Option<&str>, op: Operation) -> io::Result<()> {
    let controller = Controller::open(root)?;
    let pending = regular(&root.join("transaction"))?;
    if matches!(op, Operation::Recover) {
        if pending {
            controller.restore(Journal::resume(root)?)?;
        } else {
            println!("no pending transaction");
        }
        return Ok(());
    }
    if pending {
        return Err(io::Error::other(
            "unfinished transaction, run nith recover --state DIR",
        ));
    }
    let snapshot = controller.snapshot()?;
    if expected.is_some_and(|token| token != snapshot.revision) {
        return Err(io::Error::other("stale revision"));
    }
    let old = controller.check(&snapshot)?;
    let (units, previous) = match op {
        Operation::Apply(units) => (units, None),
        Operation::Rollback => {
            let (previous, current) = header(&root.join("last"))?;
            if current != old || previous == current {
                return Err(io::Error::other("invalid last successful transition"));
            }
            (generations::read(root, previous)?, Some(previous))
        }
        Operation::Recover => unreachable!(),
    };
    controller.check_limits(&snapshot, &units)?;
    let steps = snapshot.actions(&units).map_err(io::Error::other)?;
    if steps.is_empty() {
        println!("generation {old} unchanged");
        return Ok(());
    }
    let new = match previous {
        Some(id) => id,
        None if snapshot.units == units => old,
        None => generations::add(root, &units)?,
    };
    let mut journal = Journal::begin(root, old, new)?;
    checkpoint("begin", 0);
    if let Err(e) = controller.reconcile(&mut journal, snapshot, new, &units) {
        if journal.attempts == 0 {
            journal.finish(root, "aborted")?;
            return Err(e);
        }
        if let Err(restore) = controller.restore(journal) {
            return Err(io::Error::other(format!(
                "{e}, recovery incomplete: {restore}, {EXTERNAL}. Keep transaction and run nith recover --state DIR"
            )));
        }
        return Err(e);
    }
    checkpoint("commit", journal.attempts);
    journal.finish(root, if new == old { "reconciled" } else { "last" })?;
    println!("generation {new} active");
    Ok(())
}
