//! Runtime observations are read through an explicit socket. A Nith client
//! must not silently treat an incompatible or partial reply as an empty graph.
use crate::{graph, plan, Unit};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::Duration;

pub struct Snapshot {
    pub revision: String,
    pub scope: String,
    pub units: Vec<Unit>,
    pub active: BTreeSet<String>,
    pub holds: BTreeMap<String, bool>,
    pub changing: Option<String>,
}

fn error(e: std::io::Error) -> String {
    format!("ninit socket: {e}")
}

pub fn exchange(socket: &Path, command: &str, timeout: Duration) -> Result<String, String> {
    let mut stream = UnixStream::connect(socket).map_err(error)?;
    stream.set_read_timeout(Some(timeout)).map_err(error)?;
    stream.set_write_timeout(Some(timeout)).map_err(error)?;
    writeln!(stream, "{command}").map_err(error)?;
    let mut buf = String::new();
    stream
        .take(16 * 1024 * 1024 + 1)
        .read_to_string(&mut buf)
        .map_err(error)?;
    if let Some(reason) = buf.strip_prefix("-ERR ") {
        return Err(format!("ninit: {}", reason.trim()));
    }
    if buf.len() > 16 * 1024 * 1024 || !buf.ends_with("+OK\n") {
        return Err("ninit: incomplete or oversized response".into());
    }
    buf.truncate(buf.len() - 4);
    Ok(buf)
}

const INVALID: &str = "invalid ninit snapshot";

struct Row<'a> {
    name: &'a str,
    state: &'a str,
    pid: u32,
    failed: bool,
    restart: bool,
    kind: &'a str,
    rank: &'a str,
    hold: &'a str,
    edges: &'a str,
}

// Both snapshot variants have the same header and rows. Only the full
// snapshot may have a trailing plan. Do not trust the count for allocation.
fn visit_rows<'a>(
    reply: &'a str,
    mut visit: impl FnMut(Row<'a>) -> Result<(), String>,
) -> Result<(&'a str, &'a str, &'a str), String> {
    let (header, mut body) = reply.split_once('\n').ok_or(INVALID)?;
    let columns: Vec<_> = header.splitn(5, '\t').collect();
    let ["ninit-snapshot-1", revision, scope, count] = columns.as_slice() else {
        return Err(INVALID.into());
    };
    if !(matches!(*scope, "system" | "test")
        || scope.starts_with("sandbox@")
        || scope.starts_with("user@"))
        || revision.is_empty()
        || !revision.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-')
    {
        return Err(INVALID.into());
    }
    let count = count.parse::<usize>().map_err(|_| INVALID)?;
    for _ in 0..count {
        let (line, tail) = body.split_once('\n').ok_or(INVALID)?;
        body = tail;
        let fields: Vec<_> = line.splitn(10, '\t').collect();
        let [name, state, pid, failed, restart, kind, rank, hold, edges] = fields.as_slice() else {
            return Err(INVALID.into());
        };
        if name.is_empty()
            || !name.bytes().all(|b| b.is_ascii_graphic())
            || !matches!(*state, "up" | "down" | "starting" | "stopping" | "waiting")
            || !matches!(*failed, "0" | "1")
            || !matches!(*restart, "0" | "1")
            || !matches!(*kind, "internal" | "target" | "scripted" | "process")
            || !matches!(*hold, "-" | "up" | "down")
        {
            return Err(INVALID.into());
        }
        visit(Row {
            name,
            state,
            pid: pid.parse().map_err(|_| INVALID)?,
            failed: *failed == "1",
            restart: *restart == "1",
            kind,
            rank,
            hold,
            edges,
        })?;
    }
    Ok((revision, scope, body))
}

/// Ask for a single compact view. No program arguments or service
/// environment are requested, even when displaying just one service.
pub fn processes(socket: &Path, name: Option<&str>) -> Result<String, String> {
    let reply = exchange(socket, "snapshot 0 0 0", Duration::from_secs(8))?;
    process_table(&reply, name)
}

fn process_table(reply: &str, name: Option<&str>) -> Result<String, String> {
    use std::fmt::Write as _;

    let mut output = String::from("SERVICE\tSTATE\tPID\tTYPE\n");
    let mut ranks = BTreeMap::new();
    let (_, _, tail) = visit_rows(reply, |row| {
        // With no appended plan, check the manager's dependency order here.
        let rank = row.rank.parse::<u32>().map_err(|_| INVALID)?;
        for edge in row.edges.split_whitespace() {
            if !edge.starts_with(['+', '?', '>'])
                || !ranks.get(&edge[1..]).is_some_and(|&prev| prev < rank)
            {
                return Err(INVALID.into());
            }
        }
        if ranks.insert(row.name, rank).is_some() {
            return Err(INVALID.into());
        }
        if name.is_none_or(|selected| selected == row.name) {
            let state = if row.state == "down" && row.failed {
                "failed"
            } else {
                row.state
            };
            write!(output, "{}\t{state}\t", row.name).unwrap();
            if row.pid == 0 {
                output.push('-');
            } else {
                write!(output, "{}", row.pid).unwrap();
            }
            writeln!(output, "\t{}", row.kind).unwrap();
        }
        Ok(())
    })?;
    if !tail.is_empty() || !ranks.contains_key("boot") {
        return Err(INVALID.into());
    }
    if name.is_some_and(|selected| !ranks.contains_key(selected)) {
        return Err("unknown unit in the service graph".into());
    }
    Ok(output)
}

impl Snapshot {
    pub fn read(socket: &Path) -> Result<Self, String> {
        Self::parse(&exchange(
            socket,
            "snapshot 0 0 0 full",
            Duration::from_secs(8),
        )?)
    }

    fn parse(reply: &str) -> Result<Self, String> {
        let mut rows = Vec::new();
        let mut active = BTreeSet::new();
        let mut holds = BTreeMap::new();
        let mut changing = None;
        let (revision, scope, body) = visit_rows(reply, |row| {
            if row.state == "up" {
                active.insert(row.name.to_string());
            }
            if row.restart || matches!(row.state, "starting" | "stopping" | "waiting") {
                changing = Some(row.name.to_string());
            }
            if row.hold != "-" {
                holds.insert(row.name.to_string(), row.hold == "up");
            }
            rows.push((row.name, row.kind, row.rank, row.edges));
            Ok(())
        })?;
        let units = plan::decode(body)?;
        if rows.len() != units.len() {
            return Err(INVALID.into());
        }
        for (row, line) in rows.iter().zip(body.lines().skip(1)) {
            let fields: Vec<_> = line.split('\0').collect();
            if *row != (fields[0], fields[2], fields[1], fields[7]) {
                return Err("snapshot graph and plan disagree".into());
            }
        }
        Ok(Self {
            revision: revision.to_string(),
            scope: scope.to_string(),
            units,
            active,
            holds,
            changing,
        })
    }

    pub fn actions(&self, new: &[Unit]) -> Result<Vec<plan::Action>, String> {
        if let Some(name) = &self.changing {
            return Err(format!(
                "{name}: transition in progress, retry after it settles"
            ));
        }
        let desired = self.desired(new)?;
        let active = self.active.iter().map(String::as_str).collect();
        Ok(plan::actions(&self.units, new, &active, &desired))
    }

    // Temporary holds override boot reachability, including services that
    // were explicitly started outside boot. A hard dependent cannot stay
    // active above a held-down requirement.
    pub fn desired<'a>(&self, new: &'a [Unit]) -> Result<BTreeSet<&'a str>, String> {
        if self.holds.is_empty() {
            return Ok(graph::desired(new));
        }
        let mut wanted = BTreeSet::from(["boot"]);
        let mut found = 0;
        for unit in new.iter().rev() {
            let name = unit.name.as_str();
            if let Some(&up) = self.holds.get(name) {
                found += 1;
                if up {
                    wanted.insert(name);
                } else {
                    wanted.remove(name);
                }
            }
            if wanted.contains(name) {
                wanted.extend(unit.requires.iter().chain(&unit.wants).map(String::as_str));
            }
        }
        if found != self.holds.len() {
            return Err("release temporary holds before removing their units".into());
        }
        for unit in new {
            if unit.requires.iter().any(|d| !wanted.contains(d.as_str())) {
                if self.holds.get(&unit.name) == Some(&true) {
                    return Err(format!("{}: conflicting temporary holds", unit.name));
                }
                wanted.remove(unit.name.as_str());
            }
        }
        Ok(wanted)
    }
}

#[cfg(test)]
mod tests {
    use super::{process_table, Snapshot, INVALID};

    const VIEW: &str = concat!(
        "ninit-snapshot-1\t1-b-5\tuser@demo:1e.5\t5\n",
        "worker\tup\t212\t0\t0\tprocess\t1\t-\t\n",
        "probe\tdown\t0\t1\t1\tscripted\t2\tdown\t\n",
        "once\tup\t0\t0\t0\tscripted\t3\t-\t+worker\n",
        "extra\tdown\t0\t0\t0\tprocess\t4\t-\t>once\n",
        "boot\tup\t0\t0\t0\tinternal\t5\tup\t+worker ?once\n",
    );

    #[test]
    fn processes_follow_snapshot_order_and_omit_nonprocess_pids() {
        let output = process_table(VIEW, None).unwrap();
        assert_eq!(
            output,
            concat!(
                "SERVICE\tSTATE\tPID\tTYPE\n",
                "worker\tup\t212\tprocess\n",
                "probe\tfailed\t-\tscripted\n",
                "once\tup\t-\tscripted\n",
                "extra\tdown\t-\tprocess\n",
                "boot\tup\t-\tinternal\n",
            )
        );
        assert_eq!(
            process_table(VIEW, Some("worker")).unwrap(),
            "SERVICE\tSTATE\tPID\tTYPE\nworker\tup\t212\tprocess\n"
        );
        assert!(process_table(VIEW, Some("work")).is_err());
    }

    #[test]
    fn transitions_preserve_the_current_pid_and_state() {
        for phase in ["waiting", "starting", "stopping"] {
            let view = VIEW.replace("worker\tup\t212\t0", &format!("worker\t{phase}\t212\t1"));
            assert!(process_table(&view, Some("worker"))
                .unwrap()
                .ends_with(&format!("worker\t{phase}\t212\tprocess\n")));
        }
    }

    #[test]
    fn selection_does_not_hide_corruption_in_other_rows_or_leak_definitions() {
        for view in [
            VIEW.replace("\t5\n", "\t4\n"),
            VIEW.replace("\t5\n", "\t6\n"),
            VIEW.replace("extra", "probe"),
            VIEW.replace("extra", "x\x1by"),
            VIEW.replace("down\t0", "down\t-5"),
            VIEW.replace("probe\tdown", "probe\tunknown"),
            VIEW.replace("scripted", "exec /private"),
            VIEW.replace("?once", "+missing"),
            VIEW.replace(">once", "+boot"),
            format!("{VIEW}ninit-1\nPRIVATE=123\n"),
            VIEW.trim_end().to_owned(),
        ] {
            assert_eq!(process_table(&view, Some("worker")).unwrap_err(), INVALID);
        }
    }

    #[test]
    fn full_snapshot_still_requires_its_matching_plan() {
        let compact = "ninit-snapshot-1\t1-a-0\ttest\t1\nboot\tup\t0\t0\t0\tinternal\t1\tup\t\n";
        let job = [
            "boot", "1", "internal", "0", "/", "", "30000", "", "30000", "0", "0",
        ]
        .join("\0");
        let full = format!("{compact}ninit-1\n{job}\n");
        let view = Snapshot::parse(&full).unwrap();
        assert!(view.active.contains("boot"));
        assert_eq!(view.holds.get("boot"), Some(&true));
        assert!(Snapshot::parse(compact).is_err());
        assert!(Snapshot::parse(&full.replace("internal\t1", "internal\t2")).is_err());
        assert!(process_table(&full, None).is_err());
    }
}
