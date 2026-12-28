//! Structural validation of a trusted nit-lock-v1. The installer remains
//! responsible for authenticating the index and matching the complete lock.
use super::Unit;
use std::collections::BTreeMap;
use std::fs::File;
use std::io::Read;
use std::path::Path;

const MAX_BYTES: usize = 1 << 20;
const NIX32: &[u8] = b"0123456789abcdfghijklmnpqrsvwxyz";

pub(super) struct Lock {
    pub(super) text: String,
    paths: BTreeMap<String, String>,
}

fn token(value: &str, extra: &[u8]) -> bool {
    (1..=128).contains(&value.len())
        && value.as_bytes()[0].is_ascii_alphanumeric()
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || extra.contains(&b))
}

fn store_path(path: &str) -> bool {
    let Some((hash, name)) = path
        .strip_prefix("/nix/store/")
        .and_then(|s| s.split_once('-'))
    else {
        return false;
    };
    hash.len() == 32 && hash.bytes().all(|b| NIX32.contains(&b)) && token(name, b"._+-?=")
}

impl Lock {
    pub(super) fn read(file: &Path, system: &str) -> Result<Self, String> {
        if !matches!(system, "x86_64-linux" | "aarch64-linux") {
            return Err(format!("unsupported package platform {system:?}"));
        }
        let mut text = String::new();
        File::open(file)
            .and_then(|f| f.take((MAX_BYTES + 1) as u64).read_to_string(&mut text))
            .map_err(|e| e.to_string())?;
        if text.len() > MAX_BYTES {
            return Err("package lock exceeds 1 MiB".into());
        }
        let mut lines = text
            .strip_suffix('\n')
            .ok_or("missing final LF")?
            .split('\n');
        let header: Vec<_> = lines.next().unwrap().splitn(7, '\t').collect();
        let &["nit-lock-v1", "nit-index-v1", rev, platform, digest, count] = header.as_slice()
        else {
            return Err("expected nit-lock-v1 header".into());
        };
        if platform != system {
            return Err(format!(
                "package platform mismatch (expected {system}, got {platform:?})"
            ));
        }
        if rev.len() != 40 || !rev.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
            return Err("invalid nixpkgs revision".into());
        }
        if !digest.strip_prefix("sha256:").is_some_and(|hash| {
            hash.len() == 52
                && hash.starts_with(['0', '1'])
                && hash.bytes().all(|b| NIX32.contains(&b))
        }) {
            return Err("invalid index hash".into());
        }
        // Validate even unused rows. Never allocate using the supplied count.
        let mut paths = BTreeMap::new();
        let mut previous = None;
        for (i, line) in lines.enumerate() {
            let n = i + 2;
            let fields: Vec<_> = line.splitn(4, '\t').collect();
            let &[attr, version, path] = fields.as_slice() else {
                return Err(format!("expected three fields at line {n}"));
            };
            if !token(attr, b"_-") || !token(version, b"._+-") || !store_path(path) {
                return Err(format!("invalid package at line {n}"));
            }
            if previous.is_some_and(|prev| prev >= attr) {
                return Err(format!("duplicate or unordered package at line {n}"));
            }
            paths.insert(attr.to_owned(), path.to_owned());
            previous = Some(attr);
        }
        if paths.is_empty() || count != paths.len().to_string() {
            return Err("invalid package count".into());
        }
        Ok(Self { paths, text })
    }
}

pub(super) fn resolve(unit: &mut Unit, lock: Option<&Lock>) -> Result<(), String> {
    let start = unit.exec.as_mut().and_then(|args| args.first_mut());
    for (field, first) in [("exec", start), ("stop_exec", unit.stop_exec.first_mut())] {
        let Some(arg) = first else { continue };
        let Some(reference) = arg.strip_prefix("pkg:") else {
            continue;
        };
        let (attr, program) = reference
            .split_once('/')
            .filter(|(attr, name)| {
                token(attr, b"_-")
                    && (1..=255).contains(&name.len())
                    && !matches!(*name, "." | "..")
                    && !name.contains(['/', '\\'])
            })
            .ok_or_else(|| {
                format!("{field}: expected pkg:attribute/program with a single filename")
            })?;
        let packages = lock
            .ok_or_else(|| format!("{field}: package reference requires a packages declaration"))?;
        let path = packages
            .paths
            .get(attr)
            .ok_or_else(|| format!("{field}: package {attr:?} absent from lock"))?;
        *arg = format!("{path}/bin/{program}");
    }
    Ok(())
}
