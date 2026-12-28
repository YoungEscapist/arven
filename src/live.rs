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

impl Snapshot {
    pub fn read(socket: &Path) -> Result<Self, String> {
        Self::parse(&exchange(
            socket,
            "snapshot 0 0 0 full",
            Duration::from_secs(8),
        )?)
    }

    fn parse(reply: &str) -> Result<Self, String> {
        let invalid = "invalid ninit snapshot";
        let (header, mut body) = reply.split_once('\n').ok_or(invalid)?;
        let columns: Vec<_> = header.split('\t').collect();
        let ["ninit-snapshot-1", revision, scope, count] = columns.as_slice() else {
            return Err(invalid.into());
        };
        if !(matches!(*scope, "system" | "test")
            || scope.starts_with("sandbox@")
            || scope.starts_with("user@"))
            || revision.is_empty()
            || !revision.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-')
        {
            return Err(invalid.into());
        }
        let count = count.parse::<usize>().map_err(|_| invalid)?;
        let mut rows = Vec::new();
        let mut active = BTreeSet::new();
        let mut holds = BTreeMap::new();
        let mut changing = None;
        for _ in 0..count {
            let (line, tail) = body.split_once('\n').ok_or(invalid)?;
            body = tail;
            let fields: Vec<_> = line.split('\t').collect();
            let [name, state, pid, failed, restart, kind, rank, hold, edges] = fields.as_slice()
            else {
                return Err(invalid.into());
            };
            if pid.parse::<u32>().is_err()
                || !matches!(*failed, "0" | "1")
                || !matches!(*restart, "0" | "1")
            {
                return Err(invalid.into());
            }
            match *state {
                "up" => {
                    active.insert(name.to_string());
                }
                "down" => (),
                "starting" | "stopping" | "waiting" => {
                    changing = Some(name.to_string());
                }
                _ => return Err(invalid.into()),
            }
            if *restart == "1" {
                changing = Some(name.to_string());
            }
            match *hold {
                "up" | "down" => {
                    holds.insert(name.to_string(), *hold == "up");
                }
                "-" => (),
                _ => return Err(invalid.into()),
            }
            rows.push((*name, *kind, *rank, *edges));
        }
        let units = plan::decode(body)?;
        if rows.len() != units.len() {
            return Err(invalid.into());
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
