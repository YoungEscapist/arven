use crate::language::RestartPolicy;
use crate::{StartMode, Unit};
use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::fs;
use std::io;
use std::os::unix::fs::DirBuilderExt;
use std::path::Path;

// ninit-2 adds three fields immediately before argv. Preserve byte-for-byte
// ninit-1 compatibility on graphs that need no native restart policies.
fn encode(units: &[Unit]) -> String {
    let extended = units.iter().any(|unit| unit.restart.is_some());
    let mut plan = String::from(if extended { "ninit-2\n" } else { "ninit-1\n" });
    for (index, unit) in units.iter().enumerate() {
        let kind = match (&unit.exec, unit.mode) {
            (None, _) => "internal",
            (Some(_), StartMode::Oneshot) => "scripted",
            (Some(_), _) => "process",
        };
        let argv = unit.exec.as_deref().unwrap_or_default();
        let mut edges = Vec::new();
        for (prefix, names) in [
            ('+', &unit.requires),
            ('?', &unit.wants),
            ('>', &unit.after),
        ] {
            edges.extend(names.iter().map(|name| format!("{prefix}{name}")));
        }
        let fields: [&str; 11] = [
            &unit.name,
            &(index + 1).to_string(),
            kind,
            if unit.mode == StartMode::ReadyFd {
                "1"
            } else {
                "0"
            },
            "/",
            "",
            &unit.start_ms.to_string(),
            &edges.join(" "),
            &unit.stop_ms.to_string(),
            &argv.len().to_string(),
            &unit.stop_exec.len().to_string(),
        ];
        plan.push_str(&fields.join("\0"));
        if extended {
            for n in RestartPolicy::fields(unit.restart) {
                write!(&mut plan, "\0{n}").unwrap();
            }
        }
        for arg in argv.iter().chain(&unit.stop_exec) {
            plan.push('\0');
            plan.push_str(arg);
        }
        plan.push('\n');
    }
    plan
}

pub fn write(units: &[Unit], out: &Path) -> io::Result<()> {
    let data = encode(units);
    // Only build into a fresh private directory. The plan appears last,
    // so a reader can never accept a partially written set of jobs.
    fs::DirBuilder::new().mode(0o700).create(out)?;
    let temp = out.join("plan.tmp");
    let dispatch = out.join("dispatch");
    let result = (|| {
        fs::write(&temp, data)?;
        // Fixed bootstrap table enforced by ninit-1. make check-verified
        // regenerates it independently with the Rattle engine.
        fs::write(&dispatch, b"00001202")?;
        fs::rename(&temp, out.join("plan"))
    })();
    if result.is_err() {
        let _ = fs::remove_file(temp);
        let _ = fs::remove_file(dispatch);
        let _ = fs::remove_dir(out);
    }
    result
}

// A source-level difference, not a transaction against a running manager.
pub fn diff(old: &[Unit], new: &[Unit]) -> String {
    let mut changes = BTreeMap::new();
    for unit in old {
        changes.insert(&unit.name, (Some(unit), None));
    }
    for unit in new {
        changes.entry(&unit.name).or_default().1 = Some(unit);
    }
    let mut output = String::new();
    for (name, pair) in changes {
        let action = match pair {
            (None, Some(_)) => '+',
            (Some(_), None) => '-',
            (Some(a), Some(b)) if a != b => '~',
            _ => continue,
        };
        writeln!(&mut output, "{action} {name}").unwrap();
    }
    output
}

// Offline preview. Assumes the old generation has converged. Changes to a
// required job also stop its dependents, exactly as Plan::stop does in PID 1.
// wants/after have no such propagation. Preserve independent running jobs.
pub fn transition(old: &[Unit], new: &[Unit]) -> String {
    if old == new {
        return String::new();
    }
    let before = crate::graph::desired(old);
    let after = crate::graph::desired(new);
    let next: BTreeMap<_, _> = new.iter().map(|u| (u.name.as_str(), u)).collect();
    let mut keep = std::collections::BTreeSet::new();
    let mut stop = Vec::new();
    for unit in old {
        let name = unit.name.as_str();
        if !before.contains(name) {
            continue;
        }
        if after.contains(name)
            && next.get(name) == Some(&unit)
            && unit.requires.iter().all(|d| keep.contains(d.as_str()))
        {
            keep.insert(name);
        } else {
            stop.push(name);
        }
    }
    let mut result = String::new();
    for name in stop.into_iter().rev() {
        writeln!(&mut result, "stop {name}").unwrap();
    }
    result.push_str("rescan\n");
    for unit in new {
        let name = unit.name.as_str();
        if after.contains(name) && !keep.contains(name) {
            writeln!(&mut result, "start {name}").unwrap();
        }
    }
    result
}
