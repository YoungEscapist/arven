//! Read-only local cache checks. A valid cache path does not authorise its
//! installation or attest a name-to-path mapping. Those require a signed lock.
use crate::{archive, catalog, install, narinfo};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, ErrorKind, Write};
use std::path::Path;

const USAGE: &str =
    "usage: nit cache-status [--total] --metadata DIR [--metadata DIR ...] --archives DIR STORE_PATH... | nit cache-status --needed --metadata DIR [--metadata DIR ...] STORE_PATH...";
const MAX_ROOTS: usize = 32;
const MAX_TOTAL_ROOTS: usize = 128;
const MAX_DIRS: usize = 4;
const MAX_OBJECT: u64 = install::MAX_OBJECT as u64;

fn directory(path: &Path) -> Result<(), String> {
    match path.symlink_metadata() {
        Ok(meta) if meta.is_dir() => Ok(()),
        Ok(_) => Err(format!("expected a cache directory: {}", path.display())),
        Err(e) if e.kind() == ErrorKind::NotFound => Ok(()),
        Err(e) => Err(format!("cannot inspect {}: {e}", path.display())),
    }
}

type Graph = BTreeMap<String, narinfo::VerifiedNarInfo>;

struct Inventory<'a> {
    nar_bytes: u64,
    files: BTreeMap<&'a str, &'a narinfo::VerifiedNarInfo>,
    missing: BTreeSet<&'a str>,
}

// Distinct store paths can have the same NAR. Count both installed paths,
// but read the shared compressed file only once and reject inconsistent sizes.
fn inventory(graph: &Graph, limit: u64) -> Result<Inventory<'_>, String> {
    let mut nar_bytes = 0;
    let mut files = BTreeMap::new();
    for (path, info) in graph {
        if info.nar_size > MAX_OBJECT || info.nar_size % 8 != 0 || info.file_size > MAX_OBJECT {
            return Err(format!("unsupported NAR size for {path}"));
        }
        nar_bytes += info.nar_size;
        if nar_bytes > limit {
            return Err("cache check size limit exceeded".into());
        }
        if let Some(old) = files.insert(info.url.as_str(), info) {
            if old.nar_size != info.nar_size
                || old.nar_hash != info.nar_hash
                || old.file_size != info.file_size
                || old.file_hash != info.file_hash
            {
                return Err("conflicting metadata for a shared archive".into());
            }
        }
    }
    Ok(Inventory {
        nar_bytes,
        files,
        missing: BTreeSet::new(),
    })
}

/// Missing records elsewhere cannot hide damaged bytes.
fn inspect<'a>(graph: &'a Graph, archives: &Path, limit: u64) -> Result<Inventory<'a>, String> {
    let mut result = inventory(graph, limit)?;
    for (&url, info) in &result.files {
        let file = archives.join(url);
        match file.symlink_metadata() {
            Err(e) if e.kind() == ErrorKind::NotFound => {
                result.missing.insert(url);
            }
            Err(e) => return Err(format!("cannot inspect {}: {e}", file.display())),
            Ok(_) => archive::check(&file, info, MAX_OBJECT)?,
        }
    }
    Ok(result)
}

fn total(roots: &[&str], graph: &Graph, inventory: &Inventory<'_>) -> (bool, String) {
    // partial() can contain a signed subgraph even when a root or a
    // dependency is absent. Never present that subgraph as a complete size.
    let missing = |path: &str| !graph.contains_key(path);
    if roots.iter().any(|root| missing(root))
        || graph
            .values()
            .any(|node| node.references.iter().any(|p| missing(p)))
    {
        return (false, "total\tmissing-metadata\t-\t-\t-\t-\t-\t-".into());
    }
    let bytes: u64 = inventory.files.values().map(|info| info.file_size).sum();
    let needed: u64 = inventory
        .missing
        .iter()
        .map(|url| inventory.files[url].file_size)
        .sum();
    let ready = inventory.missing.is_empty();
    let status = if ready { "verified" } else { "missing-archive" };
    (
        ready,
        format!(
            "total\t{status}\t{}\t{}\t{}\t{bytes}\t{}\t{needed}",
            graph.len(),
            inventory.nar_bytes,
            inventory.files.len(),
            inventory.missing.len()
        ),
    )
}

/// Count shared dependencies only once per root. The full graph, including
/// cycles and missing nodes, was already bounded by the signed metadata walk.
fn describe(root: &str, graph: &Graph, absent: &BTreeSet<&str>) -> Result<(bool, String), String> {
    let mut pending = vec![root];
    let mut seen = BTreeSet::new();
    let mut size = 0u64;
    let mut ready = true;
    while let Some(path) = pending.pop() {
        if !seen.insert(path) {
            continue;
        }
        let Some(info) = graph.get(path) else {
            return Ok((false, format!("{root}\tmissing-metadata\t-\t-")));
        };
        size += info.nar_size;
        if size > install::MAX_IMAGE {
            return Err(format!("closure size limit exceeded: {root}"));
        }
        ready &= !absent.contains(info.url.as_str());
        pending.extend(info.references.iter().map(String::as_str));
    }
    let status = if ready { "verified" } else { "missing-archive" };
    Ok((ready, format!("{root}\t{status}\t{}\t{size}", seen.len())))
}

pub(crate) fn run(args: &[String]) -> Result<bool, String> {
    let mut dirs = Vec::new();
    let mut archives = None;
    let combined = args.first().is_some_and(|s| s == "--total");
    let needed = args.first().is_some_and(|s| s == "--needed");
    let limit = if combined || needed {
        MAX_TOTAL_ROOTS
    } else {
        MAX_ROOTS
    };
    let mut params = if combined || needed { &args[1..] } else { args };
    while let [flag, value, rest @ ..] = params {
        if !flag.starts_with("--") {
            break;
        }
        if value.is_empty() || value.starts_with("--") {
            return Err(USAGE.into());
        }
        let path = Path::new(value);
        match flag.as_str() {
            "--metadata" if dirs.len() < MAX_DIRS && !dirs.contains(&path) => dirs.push(path),
            "--archives" if !needed && archives.is_none() => archives = Some(path),
            _ => return Err(USAGE.into()),
        }
        params = rest;
    }
    if dirs.is_empty() || !(1..=limit).contains(&params.len()) {
        return Err(USAGE.into());
    }
    let roots: Vec<_> = params.iter().map(String::as_str).collect();
    if roots.iter().any(|r| !catalog::store_path(r))
        || roots.iter().collect::<BTreeSet<_>>().len() != roots.len()
    {
        return Err("expected distinct Nix store paths".into());
    }
    for dir in &dirs {
        directory(dir)?;
    }
    if needed {
        let names = narinfo::needed(&roots, &dirs)?;
        let mut out = io::stdout().lock();
        for name in names {
            writeln!(out, "{name}").map_err(|e| e.to_string())?;
        }
        return Ok(true);
    }
    let archives = archives.ok_or(USAGE)?;
    directory(archives)?;
    directory(&archives.join("nar"))?;
    let graph = narinfo::partial(&roots, &dirs)?;
    // Legacy per-root checks can batch a pair of platform closures. A
    // combined query covers the package set for one guest.
    let budget = if combined {
        install::MAX_IMAGE
    } else {
        2 * install::MAX_IMAGE
    };
    let inventory = inspect(&graph, archives, budget)?;
    if combined {
        let (ready, summary) = total(&roots, &graph, &inventory);
        writeln!(io::stdout().lock(), "{summary}").map_err(|e| e.to_string())?;
        return Ok(ready);
    }
    let mut complete = true;
    let mut result = Vec::new();
    for root in roots {
        let (ready, line) = describe(root, &graph, &inventory.missing)?;
        complete &= ready;
        result.push(line);
    }
    writeln!(io::stdout().lock(), "{}", result.join("\n")).map_err(|e| e.to_string())?;
    Ok(complete)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(path: &str) -> narinfo::VerifiedNarInfo {
        narinfo::VerifiedNarInfo {
            path: path.into(),
            nar_hash: "same contents".into(),
            nar_size: 80,
            references: vec![path.into()],
            file_hash: "same archive".into(),
            file_size: 20,
            url: "shared.nar.zst".into(),
            compression: "zstd".into(),
        }
    }

    #[test]
    fn one_archive_can_supply_two_distinct_install_locations() {
        let graph = Graph::from([("one".into(), record("one")), ("two".into(), record("two"))]);
        let mut files = inventory(&graph, 160).unwrap();
        assert_eq!(files.files.len(), 1);
        assert_eq!(files.nar_bytes, 160);
        assert_eq!(
            total(&["one", "two"], &graph, &files),
            (true, "total\tverified\t2\t160\t1\t20\t0\t0".into())
        );
        files.missing.insert("shared.nar.zst");
        assert_eq!(
            total(&["one", "two"], &graph, &files),
            (false, "total\tmissing-archive\t2\t160\t1\t20\t1\t20".into())
        );
        assert!(inventory(&graph, 159).is_err());
    }

    #[test]
    fn conflicting_descriptions_of_one_archive_are_not_summed() {
        let mut graph = Graph::from([("one".into(), record("one")), ("two".into(), record("two"))]);
        graph.get_mut("two").unwrap().file_size = 21;
        assert!(inventory(&graph, 160).is_err());
        let next = graph.get_mut("two").unwrap();
        next.file_size = 20;
        next.file_hash = "another".into();
        assert!(inventory(&graph, 160).is_err());
    }
}
