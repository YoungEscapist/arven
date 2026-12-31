use crate::language::{endpoint, Credentials, Isolation, RestartPolicy};
use crate::{StartMode, Unit};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write as _;
use std::fs;
use std::io;
use std::os::unix::fs::DirBuilderExt;
use std::path::Path;

// Keep existing wire formats when no additional fields are needed.
// cwd has a dedicated field even in ninit-1.
pub fn encode(units: &[Unit]) -> String {
    let v5 = units.iter().any(|unit| unit.isolation.workload.is_some());
    let v4 = units
        .iter()
        .any(|unit| unit.isolation.requested() || unit.listen.is_some());
    let credentials = v4 || units.iter().any(|unit| unit.credentials.is_some());
    let extended = credentials || units.iter().any(|unit| unit.restart.is_some());
    let mut plan = String::from(if v5 {
        "ninit-5\n"
    } else if v4 {
        "ninit-4\n"
    } else if credentials {
        "ninit-3\n"
    } else if extended {
        "ninit-2\n"
    } else {
        "ninit-1\n"
    });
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
            &unit.cwd,
            unit.log.as_deref().unwrap_or(""),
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
        if credentials {
            Credentials::append(&mut plan, unit.credentials.as_ref());
        }
        if v4 {
            unit.isolation.append(&mut plan);
            endpoint::append(&mut plan, unit.listen.as_deref());
        }
        if v5 {
            unit.isolation.append_workload(&mut plan);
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

/// List only entry points. Validated names and paths cannot contain tabs or LF.
pub fn commands(units: &[Unit]) -> String {
    let mut output = String::new();
    for unit in units {
        if let Some(argv) = &unit.exec {
            writeln!(output, "{}\texec\t{}", unit.name, argv[0]).unwrap();
        }
        if let Some(program) = unit.stop_exec.first() {
            writeln!(output, "{}\tstop_exec\t{program}", unit.name).unwrap();
        }
    }
    output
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
        Some("ninit-3") => 18,
        Some("ninit-4") => 22,
        Some("ninit-5") => 23,
        _ => return Err(invalid.into()),
    };
    let mut units = Vec::new();
    for line in lines {
        let f: Vec<_> = line.split('\0').collect();
        if f.len() < fixed {
            return Err(invalid.into());
        }
        let (credentials, first) = if fixed >= 18 {
            Credentials::read(&f)?
        } else {
            (None, fixed)
        };
        let (isolation, first) = if fixed >= 22 {
            Isolation::read(&f, first)?
        } else {
            (Isolation::default(), first)
        };
        let (listen, first) = if fixed >= 22 {
            endpoint::read(&f, first)?
        } else {
            (None, first)
        };
        let (isolation, first) = if fixed == 23 {
            isolation.read_workload(&f, first)?
        } else {
            (isolation, first)
        };
        let argc = f[9].parse::<usize>().map_err(|_| invalid)?;
        let stopc = f[10].parse::<usize>().map_err(|_| invalid)?;
        if argc > f.len() - first || stopc != f.len() - first - argc {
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
            credentials,
            isolation,
            listen,
            log: (!f[5].is_empty()).then(|| f[5].to_owned()),
            cwd: f[4].into(),
            name: f[0].into(),
            exec: (argc != 0).then(|| strings(&f[first..first + argc])),
            mode,
            start_ms: duration(f[6])?,
            stop_ms: duration(f[8])?,
            stop_exec: strings(&f[first + argc..]),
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{graph, language::parser};

    fn plan(options: &str) -> Result<String, String> {
        let input = format!(r#"target boot {{}} service svc {{ exec = ["/job", ""] {options} }}"#);
        let parsed = parser::parse(&input)?
            .into_iter()
            .map(|item| match item.declaration {
                parser::Declaration::Unit(unit) => unit,
                _ => unreachable!(),
            })
            .collect();
        let data = encode(&graph::order(parsed)?);
        assert_eq!(encode(&decode(&data)?), data);
        Ok(data)
    }

    #[test]
    fn only_programs_from_every_plan_format() {
        for options in [
            "",
            "restart=on_failure",
            r#"env=["KEY=secret"]"#,
            "isolation=basic",
            "workload=background",
        ] {
            let data = plan(options).unwrap();
            assert_eq!(commands(&decode(&data).unwrap()), "svc\texec\t/job\n");
        }
        let data = plan(
            r#"type=oneshot stop_exec=["/stop job", "private"] log="/tmp/private" env=["KEY=secret"]"#,
        )
        .unwrap();
        assert_eq!(
            commands(&decode(&data).unwrap()),
            "svc\texec\t/job\nsvc\tstop_exec\t/stop job\n"
        );
        for broken in ["/stop\tjob", "relative"] {
            assert!(decode(&data.replace("/stop job", broken)).is_err());
        }
    }

    #[test]
    fn canonical_credentials_and_legacy_headers() {
        let legacy = plan("").unwrap();
        assert_eq!(legacy, plan("cwd=\"/\"").unwrap());
        assert!(plan("cwd=\"/work\"").unwrap().starts_with("ninit-1\n"));
        assert!(plan("restart=on_failure").unwrap().starts_with("ninit-2\n"));
        assert!(plan("env=[]").unwrap().starts_with("ninit-3\n"));
        let selected = plan("gid=12 uid=13").unwrap();
        assert_eq!(selected, plan("uid=13 gid=12 groups=[] env=[]").unwrap());
        assert!(selected.starts_with("ninit-3\n"));
        assert_eq!(
            plan(r#"restart=on_failure env=["B=2", "A=1"] uid=5 gid=7 groups=[9,8]"#).unwrap(),
            plan(r#"uid=5 gid=7 groups=[8,9] env=["A=1", "B=2"] restart=on_failure"#).unwrap()
        );
    }

    #[test]
    fn combined_service_context() {
        let data = plan(r#"isolation=private_net uid=25 gid=67 env=["LANG=C"] groups=[3] cpu_percent=42 memory_max=32MiB listen="/run/job.sock" log="/run/job.log" restart=on_failure readiness=fd"#).unwrap();
        assert!(data.starts_with("ninit-4\n"));
        assert!(data.contains("LANG=C\x00private_net\x0042\x0033554432\x00/run/job.sock\x00/job"));
        assert!(data.contains("/run/job.log\x00"));
        assert!(decode(&data.replace("/run/job.sock", "/run/job.log")).is_err());
    }

    #[test]
    fn workload_roundtrip() {
        let options = r#"isolation=basic uid=1 gid=2 env=["X=1"] groups=[3] cpu_percent=25 memory_max=16MiB listen="/run/job.sock" readiness=fd"#;
        let old = plan(options).unwrap();
        assert!(old.starts_with("ninit-4\n"));
        for class in ["background", "normal", "interactive"] {
            let data = plan(&format!("{options} workload={class}")).unwrap();
            assert!(data.starts_with("ninit-5\n"));
            assert!(data.contains(&format!("/run/job.sock\0{class}\0/job\0\n")));
            for value in ["", "25", "foreground", "Normal", "normal\0"] {
                assert!(decode(&data.replace(class, value)).is_err());
            }
        }
        for options in [
            "workload=none",
            "workload=400",
            "workload=Interactive",
            r#"workload="normal""#,
            "workload=normal workload=background",
        ] {
            assert!(plan(options).is_err(), "unexpectedly accepted {options}");
        }
        assert!(parser::parse("target boot { workload=normal }").is_err());
    }

    #[test]
    fn canonical_isolation_and_limits() {
        let data = plan("isolation=private_net uid=1 gid=2 groups=[3] env=[\"X=1\"] cpu_percent=10 memory_max=16MiB restart=on_failure").unwrap();
        assert!(data.starts_with("ninit-4\n"));
        assert!(data.contains("\0X=1\0private_net\010\016777216\0\0/job\0\n"));
        assert_eq!(plan("memory_max=16MiB"), plan("memory_max=16777216"));
        assert_eq!(plan("memory_max=1GiB"), plan("memory_max=1048576KiB"));
        assert!(plan("isolation=basic").unwrap().starts_with("ninit-4\n"));
        assert!(plan("cpu_percent=100").is_ok());
        assert!(plan("cpu_percent=1").is_ok());
        for options in [
            "isolation=none",
            "isolation=basic isolation=private_net",
            "cpu_percent=0",
            "cpu_percent=101",
            "cpu_percent=123456789012345",
            "cpu_percent=2.5",
            "memory_max=0",
            "memory_max=1",
            "memory_max=4097",
            "memory_max=4MB",
            "memory_max=4mib",
            "memory_max=18446744073709551615GiB",
            "memory_max=9223372036854775808",
            "memory_max=1MiB memory_max=1MiB",
        ] {
            assert!(plan(options).is_err(), "unexpectedly accepted {options}");
        }
        assert!(parser::parse("target boot { isolation=basic }").is_err());
    }

    #[test]
    fn rejects_invalid_credentials() {
        for options in [
            "uid=1",
            "gid=2",
            "groups=[]",
            "groups=[1]",
            "uid=1 gid=2 groups=[3,03]",
            "uid=1 gid=2 groups=[wheel]",
            "uid=root gid=1",
            "uid=1 gid=-1",
            "uid=1 gid=4294967295",
            "uid=4294967296 gid=2",
            "uid=1 gid=2 groups=[4294967295]",
            r#"cwd=".""#,
            r#"cwd="""#,
            r#"env=["A=x", "A=y"]"#,
            r#"env=["UNIT_SV_READY_FD=3"]"#,
            r#"env=["NO_VALUE"]"#,
            r#"env=["=value"]"#,
            r#"env=["1NAME=a"]"#,
            r#"env=["BAD-NAME=1"]"#,
        ] {
            assert!(plan(options).is_err(), "unexpectedly accepted {options}");
        }
        assert!(parser::parse("target boot { env=[] }").is_err());
    }
}
