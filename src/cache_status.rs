//! Read-only local cache checks. A valid cache path does not authorise its
//! installation or attest a name-to-path mapping. Those require a signed lock.
use crate::{archive, catalog, install, narinfo};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, ErrorKind, Write};
use std::path::Path;

const USAGE: &str =
    "usage: nit cache-status --metadata DIR [--metadata DIR ...] --archives DIR STORE_PATH...";
const MAX_ROOTS: usize = 32;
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

/// Every present stream, including those shared by many roots, is inspected
/// once. Missing records elsewhere cannot hide damaged bytes.
fn inspect<'a>(graph: &'a Graph, archives: &Path) -> Result<BTreeSet<&'a str>, String> {
    let mut budget = 2 * install::MAX_IMAGE; // A pair of platform closures.
    let mut absent = BTreeSet::new();
    for (path, info) in graph {
        if info.nar_size > MAX_OBJECT || info.nar_size % 8 != 0 || info.file_size > MAX_OBJECT {
            return Err(format!("unsupported NAR size for {path}"));
        }
        budget = budget
            .checked_sub(info.nar_size)
            .ok_or("cache check size limit exceeded")?;
        let file = archives.join(&info.url);
        match file.symlink_metadata() {
            Err(e) if e.kind() == ErrorKind::NotFound => {
                absent.insert(path.as_str());
            }
            Err(e) => return Err(format!("cannot inspect {}: {e}", file.display())),
            Ok(_) => archive::check(&file, info, MAX_OBJECT)?,
        }
    }
    Ok(absent)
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
        ready &= !absent.contains(path);
        pending.extend(info.references.iter().map(String::as_str));
    }
    let status = if ready { "verified" } else { "missing-archive" };
    Ok((ready, format!("{root}\t{status}\t{}\t{size}", seen.len())))
}

pub(crate) fn run(args: &[String]) -> Result<bool, String> {
    let mut dirs = Vec::new();
    let mut archives = None;
    let mut params = args;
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
            "--archives" if archives.is_none() => archives = Some(path),
            _ => return Err(USAGE.into()),
        }
        params = rest;
    }
    let archives = archives.ok_or(USAGE)?;
    if dirs.is_empty() || !(1..=MAX_ROOTS).contains(&params.len()) {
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
    directory(archives)?;
    directory(&archives.join("nar"))?;
    let graph = narinfo::partial(&roots, &dirs)?;
    let absent = inspect(&graph, archives)?;
    let mut complete = true;
    let mut result = Vec::new();
    for root in roots {
        let (ready, line) = describe(root, &graph, &absent)?;
        complete &= ready;
        result.push(line);
    }
    writeln!(io::stdout().lock(), "{}", result.join("\n")).map_err(|e| e.to_string())?;
    Ok(complete)
}
