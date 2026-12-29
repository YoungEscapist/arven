use crate::Unit;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::Path;

// Keep identifiers usable as single filenames and in ninitctl requests.
const MAX_NAME: usize = 255;

fn validate(unit: &Unit, selection: Option<&BTreeSet<String>>) -> Result<(), String> {
    let name = &unit.name;
    if name.is_empty()
        || name.len() > MAX_NAME
        || !name.bytes().enumerate().all(|(i, b)| {
            b.is_ascii_alphanumeric() || b == b'_' || (i > 0 && matches!(b, b'.' | b'-'))
        })
    {
        return Err(format!("invalid unit name {name:?} (max {MAX_NAME} bytes)"));
    }
    super::credentials::check_cwd(&unit.cwd).map_err(|e| format!("{name}: {e}"))?;
    if unit.exec.is_none() && (unit.cwd != "/" || unit.credentials.is_some()) {
        return Err(format!("{name}: targets cannot set cwd or credentials"));
    }
    if unit.exec.is_none() && unit.isolation.requested() {
        return Err(format!(
            "{name}: targets cannot set isolation or resource limits"
        ));
    }
    unit.isolation.check().map_err(|e| format!("{name}: {e}"))?;
    if unit.listen.is_some() && (unit.exec.is_none() || unit.mode == crate::StartMode::Oneshot) {
        return Err(format!("{name}: listen requires type = process"));
    }
    if unit.log.is_some() && unit.exec.is_none() {
        return Err(format!("{name}: log requires a service"));
    }
    if let Some(settings) = &unit.credentials {
        settings.validate().map_err(|e| format!("{name}: {e}"))?;
    }
    if let Some(policy) = unit.restart {
        if unit.exec.is_none() || unit.mode == crate::StartMode::Oneshot || !policy.valid() {
            return Err(format!("{name}: invalid restart policy"));
        }
    }
    let stop = (!unit.stop_exec.is_empty()).then_some(&unit.stop_exec);
    for (field, command) in [("exec", unit.exec.as_ref()), ("stop_exec", stop)] {
        let Some(argv) = command else { continue };
        if !argv.first().is_some_and(|s| Path::new(s).is_absolute()) {
            let error = || format!("{name}: {field} requires an absolute executable path");
            // Only a source edit may see unresolved package commands. A normal
            // plan, including a decoded one, must always have absolute paths.
            let packages = selection.ok_or_else(error)?;
            let (attr, _) = super::packages::reference(field, argv.first().ok_or_else(error)?)?
                .ok_or_else(error)?;
            if !packages.is_empty() && !packages.contains(attr) {
                return Err(format!(
                    "{name}: {field} requires package {attr} in the boot list"
                ));
            }
        }
        // ninit-1 splits records on newlines and argv fields on NUL.
        if argv.iter().any(|arg| arg.contains(char::is_control)) {
            return Err(format!("{name}: control character in {field}"));
        }
    }
    Ok(())
}

fn edges(unit: &Unit) -> impl Iterator<Item = &String> {
    unit.requires.iter().chain(&unit.wants).chain(&unit.after)
}

/// Return the canonical plan order. All three edge kinds impose ordering,
/// even though only requires and wants pull a job into a start transaction.
pub fn order(units: Vec<Unit>) -> Result<Vec<Unit>, String> {
    order_source(units, None)
}

pub(super) fn order_source(
    mut units: Vec<Unit>,
    selection: Option<&BTreeSet<String>>,
) -> Result<Vec<Unit>, String> {
    if units.len() > u32::MAX as usize {
        return Err("too many units for ninit-1 ranks".into());
    }
    units.sort_unstable_by(|a, b| a.name.cmp(&b.name));
    for unit in &mut units {
        validate(unit, selection)?;
        unit.requires.sort_unstable();
        unit.wants.sort_unstable();
        unit.after.sort_unstable();
    }

    super::endpoint::validate(
        units
            .iter()
            .map(|u| (u.name.as_str(), u.listen.as_deref(), u.log.as_deref())),
    )?;
    let mut ids = HashMap::new();
    for (i, unit) in units.iter().enumerate() {
        if ids.insert(unit.name.as_str(), i).is_some() {
            return Err(format!("duplicate unit {}", unit.name));
        }
    }
    if !ids.get("boot").is_some_and(|&i| units[i].exec.is_none()) {
        return Err("expected target boot".into());
    }

    let mut ready = BTreeSet::new();
    let mut pending = vec![0; units.len()];
    let mut dependents = vec![Vec::new(); units.len()];
    for (i, unit) in units.iter().enumerate() {
        let mut seen = HashSet::new();
        for dep in edges(unit) {
            let Some(&j) = ids.get(dep.as_str()) else {
                return Err(format!("{}: unknown dependency {dep}", unit.name));
            };
            if !seen.insert(j) {
                return Err(format!("{}: duplicate dependency {dep}", unit.name));
            }
            dependents[j].push(i);
        }
        pending[i] = seen.len();
        if seen.is_empty() {
            ready.insert(i);
        }
    }

    // Indices follow lexical name order, so newly ready jobs compete with
    // all waiting jobs without depending on declaration or hash table order.
    let mut sequence = Vec::with_capacity(units.len());
    while let Some(i) = ready.pop_first() {
        sequence.push(i);
        for &j in &dependents[i] {
            pending[j] -= 1;
            if pending[j] == 0 {
                ready.insert(j);
            }
        }
    }
    if let Some(mut i) = pending.iter().position(|&n| n > 0) {
        // Every blocked job still has a blocked prerequisite. Follow one
        // until it repeats to report the cycle without unrelated jobs.
        let mut path = Vec::new();
        let mut visited = HashMap::new();
        loop {
            let start = visited.insert(i, path.len());
            path.push(units[i].name.as_str());
            if let Some(start) = start {
                return Err(format!("dependency cycle: {}", path[start..].join(" -> ")));
            }
            i = edges(&units[i])
                .map(|dep| ids[dep.as_str()])
                .find(|&j| pending[j] > 0)
                .unwrap();
        }
    }
    let mut slots: Vec<_> = units.into_iter().map(Some).collect();
    Ok(sequence
        .into_iter()
        .map(|i| slots[i].take().unwrap())
        .collect())
}

/// Compute the boot transaction from the validated output of `order`.
/// In reverse plan order each job is visited after all its dependents.
pub fn desired(units: &[Unit]) -> BTreeSet<&str> {
    let mut active = BTreeSet::from(["boot"]);
    for unit in units.iter().rev() {
        if active.contains(unit.name.as_str()) {
            active.extend(unit.requires.iter().chain(&unit.wants).map(String::as_str));
        }
    }
    active
}

#[cfg(test)]
mod tests {
    use super::*;

    fn target(name: &str, deps: &[&str]) -> Unit {
        Unit {
            name: name.into(),
            exec: None,
            mode: crate::StartMode::Immediate,
            start_ms: 5000,
            stop_ms: 2000,
            stop_exec: vec![],
            cwd: "/".into(),
            listen: None,
            log: None,
            credentials: None,
            isolation: Default::default(),
            restart: None,
            requires: deps.iter().map(|&s| s.to_owned()).collect(),
            wants: vec![],
            after: vec![],
        }
    }

    #[test]
    fn canonical_order_includes_all_edges_and_breaks_ties_by_name() {
        let mut boot = target("boot", &["z", "a"]);
        boot.wants = vec!["y".into(), "x".into()];
        boot.after = vec!["w".into(), "v".into()];
        let mut units = vec![boot, target("a", &["v"])];
        for name in ["z", "w", "v", "x", "y"] {
            units.push(target(name, &[]));
        }
        let sorted = order(units.clone()).unwrap();
        let names: Vec<_> = sorted.iter().map(|u| u.name.as_str()).collect();
        assert_eq!(names, ["v", "a", "w", "x", "y", "z", "boot"]);
        let boot = sorted.last().unwrap();
        assert_eq!(boot.requires, ["a", "z"]);
        assert_eq!(boot.wants, ["x", "y"]);
        assert_eq!(boot.after, ["v", "w"]);
        units[0].requires.reverse();
        units.reverse();
        assert_eq!(order(units).unwrap(), sorted);
    }

    #[test]
    fn requires_unique_boot_target() {
        let boot = target("boot", &[]);
        let mut service = boot.clone();
        service.exec = Some(vec!["/bin/true".into()]);
        assert!(order(vec![]).is_err());
        assert!(order(vec![service]).is_err());
        assert!(order(vec![boot.clone(), boot]).is_err());
    }

    #[test]
    fn rejects_invalid_names_and_argv() {
        let boot = target("boot", &[]);
        let check = |unit| order(vec![boot.clone(), unit]);
        for name in [
            "",
            "-invalid",
            ".dot",
            "a b",
            "a/b",
            "б",
            "a\0b",
            &"a".repeat(256),
        ] {
            assert!(check(target(name, &[])).is_err(), "{name:?}");
        }
        assert!(check(target(&"a".repeat(255), &[])).is_ok());
        let mut service = target("svc_1.test-2", &[]);
        for args in [vec![], vec!["cmd"], vec!["/cmd", "a\0b"], vec!["/cmd\n"]] {
            service.exec = Some(args.into_iter().map(String::from).collect());
            assert!(check(service.clone()).is_err());
        }
        service.exec = Some(vec!["/bin/echo".into(), "a b".into(), "".into()]);
        assert!(check(service.clone()).is_ok());
        service.mode = crate::StartMode::Oneshot;
        for stop in [vec!["relative"], vec!["/stop", "a\nb"]] {
            service.stop_exec = stop.into_iter().map(String::from).collect();
            assert!(check(service.clone()).unwrap_err().contains("stop_exec"));
        }
    }

    #[test]
    fn rejects_missing_and_duplicate_edges() {
        let mut boot = target("boot", &["a"]);
        assert!(order(vec![boot.clone()]).is_err());
        boot.after.push("a".into());
        assert!(order(vec![boot, target("a", &[])]).is_err());
        assert!(order(vec![target("boot", &["a", "a"]), target("a", &[])]).is_err());
    }

    #[test]
    fn reports_cycle_without_blocked_dependents() {
        let mut a = target("x", &[]);
        a.after.push("y".into());
        let error = order(vec![target("boot", &["x"]), a, target("y", &["x"])]).unwrap_err();
        assert_eq!(error, "dependency cycle: x -> y -> x");
        assert!(order(vec![target("boot", &["boot"])]).is_err());
    }

    #[test]
    fn desired_follows_wants_and_requires_but_not_after() {
        let mut session = target("session", &[]);
        session.wants.push("audio".into());
        session.after.push("network".into());
        let sorted = order(vec![
            target("boot", &["session"]),
            session,
            target("audio", &["bus"]),
            target("bus", &[]),
            target("network", &["dhcp"]),
            target("dhcp", &[]),
            target("unused", &["boot"]),
        ])
        .unwrap();
        assert_eq!(
            desired(&sorted),
            BTreeSet::from(["boot", "session", "audio", "bus"])
        );
    }

    #[test]
    fn deep_graph_uses_no_recursion() {
        let mut units = vec![target("boot", &["0"])];
        for i in 0..10_000 {
            units.push(target(&i.to_string(), &[&(i + 1).to_string()]));
        }
        units.push(target("10000", &[]));
        let sorted = order(units).unwrap();
        assert_eq!(desired(&sorted).len(), sorted.len());
        assert_eq!(sorted[0].name, "10000");
        assert_eq!(sorted.last().unwrap().name, "boot");
    }
}
