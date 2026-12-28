use crate::language::RestartPolicy;
use crate::{StartMode, Unit};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write as _;
use std::fs;
use std::io;
use std::os::unix::fs::DirBuilderExt;
use std::path::Path;

// ninit-2 adds three fields immediately before argv. Preserve byte-for-byte
// ninit-1 compatibility on graphs that need no native restart policies.
pub fn encode(units: &[Unit]) -> String {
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

// Accept only definitions that our own compiler could have produced. A
// NixithOS wrapper, logger or unsupported service must not be dropped on a
// round trip to a standalone Nith graph.
pub fn decode(text: &str) -> Result<Vec<Unit>, String> {
    let invalid = "not a canonical Nith service plan";
    let mut lines = text.lines();
    let fixed = match lines.next() {
        Some("ninit-1") => 11,
        Some("ninit-2") => 14,
        _ => return Err(invalid.into()),
    };
    let mut units = Vec::new();
    for line in lines {
        let f: Vec<_> = line.split('\0').collect();
        if f.len() < fixed {
            return Err(invalid.into());
        }
        let argc = f[9].parse::<usize>().map_err(|_| invalid)?;
        let stopc = f[10].parse::<usize>().map_err(|_| invalid)?;
        if argc > f.len() - fixed || stopc != f.len() - fixed - argc {
            return Err(invalid.into());
        }
        let mode = match (f[2], f[3]) {
            ("internal", "0") if argc == 0 && stopc == 0 => StartMode::Immediate,
            ("process", "0") if argc > 0 && stopc == 0 => StartMode::Immediate,
            ("process", "1") if argc > 0 && stopc == 0 => StartMode::ReadyFd,
            ("scripted", "0") if argc > 0 => StartMode::Oneshot,
            _ => return Err(invalid.into()),
        };
        let duration = |v: &str| {
            v.parse::<u32>()
                .ok()
                .filter(|&ms| ms > 0 && ms < i32::MAX as u32)
                .ok_or(invalid)
        };
        let strings = |args: &[&str]| args.iter().map(|&s| s.to_owned()).collect();
        let restart = if fixed == 11 || f[11..14] == ["0"; 3] {
            None
        } else {
            // graph::order validates ranges and rejects policies on targets
            // and oneshots. Require all three fields to round-trip.
            Some(RestartPolicy {
                delay_ms: duration(f[11])?,
                limit: duration(f[12])?,
                window_ms: duration(f[13])?,
            })
        };
        let mut unit = Unit {
            restart,
            name: f[0].into(),
            exec: (argc != 0).then(|| strings(&f[fixed..fixed + argc])),
            mode,
            start_ms: duration(f[6])?,
            stop_ms: duration(f[8])?,
            stop_exec: strings(&f[fixed + argc..]),
            requires: vec![],
            wants: vec![],
            after: vec![],
        };
        for edge in f[7].split_whitespace() {
            let deps = match edge.as_bytes()[0] {
                b'+' => &mut unit.requires,
                b'?' => &mut unit.wants,
                b'>' => &mut unit.after,
                _ => return Err(invalid.into()),
            };
            deps.push(edge[1..].into());
        }
        units.push(unit);
    }
    let units = crate::graph::order(units)?;
    if encode(&units) != text {
        return Err(invalid.into());
    }
    Ok(units)
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Action {
    Stop(String),
    Rescan,
    Start(String),
}

impl std::fmt::Display for Action {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Stop(n) => write!(f, "stop {n}"),
            Self::Start(n) => write!(f, "start {n}"),
            Self::Rescan => write!(f, "rescan"),
        }
    }
}

// Stop in reverse old order, start in new order. A required service that
// changes must take its hard dependents down with it. Weak and ordering
// edges never propagate restarts.
pub fn actions(
    old: &[Unit],
    new: &[Unit],
    active: &BTreeSet<&str>,
    desired: &BTreeSet<&str>,
) -> Vec<Action> {
    let next: BTreeMap<_, _> = new.iter().map(|u| (u.name.as_str(), u)).collect();
    let mut keep = BTreeSet::new();
    let mut result = Vec::new();
    for unit in old {
        let name = unit.name.as_str();
        if !active.contains(name) {
            continue;
        }
        if desired.contains(name)
            && next.get(name) == Some(&unit)
            && unit.requires.iter().all(|d| keep.contains(d.as_str()))
        {
            keep.insert(name);
        } else {
            result.push(Action::Stop(unit.name.clone()));
        }
    }
    result.reverse();
    if old != new {
        result.push(Action::Rescan);
    }
    for unit in new {
        let name = unit.name.as_str();
        if desired.contains(name) && !keep.contains(name) {
            result.push(Action::Start(unit.name.clone()));
        }
    }
    result
}

pub fn transition(old: &[Unit], new: &[Unit]) -> String {
    let before = crate::graph::desired(old);
    let after = crate::graph::desired(new);
    let mut result = String::new();
    for step in actions(old, new, &before, &after) {
        writeln!(&mut result, "{step}").unwrap();
    }
    result
}
