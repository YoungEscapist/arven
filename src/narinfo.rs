//! Offline verification of cache.nixos.org metadata, restricted to the zstd
//! layout of this pinned release. NAR bytes still need size and hash checks.
use crate::{archive, catalog, sodium};
use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;
use std::path::Path;

// Nix 2.35.6, src/libstore/include/nix/store/globals.hh
const CACHE_KEY: &str = "6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY=";
const MAX_RECORD: usize = 64 * 1024;
pub(crate) const MAX_PATHS: usize = 4096;
pub(crate) const MAX_METADATA: usize = 8 * 1024 * 1024;

#[derive(Debug)]
pub struct VerifiedNarInfo {
    pub path: String,
    pub nar_hash: String,
    pub nar_size: u64,
    pub references: Vec<String>,
    // Transport fields are constrained by local policy, not covered by Sig.
    pub file_hash: String,
    pub file_size: u64,
    pub url: String,
    pub compression: String,
}

fn positive(s: &str) -> Result<u64, String> {
    if s.starts_with('0') || !s.bytes().all(|b| b.is_ascii_digit()) {
        return Err("invalid size".into());
    }
    s.parse().map_err(|_| "invalid size".into())
}

pub(crate) fn digest(s: &str) -> Result<&str, String> {
    // The top Nix32 digit of a 256-bit value contributes only one bit.
    s.strip_prefix("sha256:")
        .filter(|h| {
            h.len() == 52
                && h.starts_with(['0', '1'])
                && h.bytes().all(|b| catalog::NIX32.contains(&b))
        })
        .ok_or_else(|| "invalid SHA-256 Nix32 digest".into())
}

pub(crate) fn verify(expected: &str, data: &[u8]) -> Result<VerifiedNarInfo, String> {
    let text = std::str::from_utf8(data).map_err(|_| "invalid metadata encoding")?;
    let mut fields = BTreeMap::new();
    for line in text
        .strip_suffix('\n')
        .ok_or("missing final LF")?
        .split('\n')
    {
        let (key, value) = line.split_once(": ").ok_or("malformed narinfo field")?;
        if !matches!(
            key,
            "StorePath"
                | "URL"
                | "Compression"
                | "NarHash"
                | "NarSize"
                | "References"
                | "FileHash"
                | "FileSize"
                | "Deriver"
                | "Sig"
        ) || value.contains(char::is_control)
            || fields.insert(key, value).is_some()
        {
            return Err("unknown, malformed or repeated narinfo field".into());
        }
    }
    let field = |key| {
        fields
            .get(key)
            .copied()
            .ok_or_else(|| format!("missing {key}"))
    };
    let path = field("StorePath")?;
    if path != expected || !catalog::store_path(path) {
        return Err("unexpected StorePath".into());
    }
    let nar_hash = field("NarHash")?;
    let hash = digest(nar_hash)?;
    let nar_size = positive(field("NarSize")?)?;
    let mut references = Vec::new();
    if let Some(raw) = fields.get("References") {
        for name in raw.split(' ') {
            let item = format!("/nix/store/{name}");
            if !catalog::store_path(&item) || references.last().is_some_and(|last| last >= &item) {
                return Err("invalid, duplicate or unordered reference".into());
            }
            references.push(item);
        }
    }
    // Nix ValidPathInfo::fingerprint. An absent References means the empty set.
    let fingerprint = format!("1;{path};{nar_hash};{nar_size};{}", references.join(","));
    let signature = field("Sig")?
        .strip_prefix("cache.nixos.org-1:")
        .ok_or("untrusted cache signer")?;
    sodium::verify(
        &sodium::decode(CACHE_KEY)?,
        &sodium::decode(signature)?,
        fingerprint.as_bytes(),
    )?;

    // Reject redirects and arbitrary locators. Only the canonical URL derived
    // from the signed NAR digest is supported. Never trust a compressed hash
    // or size as a substitute for checking the decoded NAR.
    let compression = field("Compression")?;
    let url = field("URL")?;
    if compression != "zstd" || url != format!("nar/{hash}.nar.zst") {
        return Err("unsupported compression or noncanonical archive URL".into());
    }
    let file_hash = field("FileHash")?;
    digest(file_hash)?;
    let file_size = positive(field("FileSize")?)?;
    if let Some(name) = fields.get("Deriver") {
        if !name.ends_with(".drv") || !catalog::store_path(&format!("/nix/store/{name}")) {
            return Err("invalid Deriver".into());
        }
    }

    Ok(VerifiedNarInfo {
        path: path.into(),
        nar_hash: nar_hash.into(),
        nar_size,
        references,
        file_hash: file_hash.into(),
        file_size,
        url: url.into(),
        compression: compression.into(),
    })
}

pub(crate) fn cache_error(roots: &[&str], path: &str, reason: String) -> String {
    let role = if roots.contains(&path) {
        "root"
    } else {
        "dependency"
    };
    format!("{role} {path}: {reason}")
}

enum CacheEntry {
    Absent(String),
    Data(Vec<u8>),
}

// The caller keeps the cache private during verification. Only absence is
// a local cache miss. Reject links, devices and FIFOs before opening a file.
fn lookup(file: &Path, kind: &str, max: usize) -> Result<CacheEntry, String> {
    match file.symlink_metadata() {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(CacheEntry::Absent(format!(
            "local cache miss: cannot read {kind} {}: {e}",
            file.display()
        ))),
        Err(e) => Err(format!("cannot inspect {kind} {}: {e}", file.display())),
        Ok(meta) if !meta.is_file() => Err(format!(
            "expected regular file for {kind}: {}",
            file.display()
        )),
        Ok(meta) if meta.len() > max as u64 => {
            Err(format!("{} exceeds {max} bytes", file.display()))
        }
        Ok(_) => {
            let (stream, len) = archive::input(file, kind, max as u64)?;
            let mut data = Vec::with_capacity(len as usize);
            stream
                .take(max as u64 + 1)
                .read_to_end(&mut data)
                .map_err(|e| e.to_string())?;
            if data.len() as u64 != len {
                return Err(format!("metadata changed during read: {}", file.display()));
            }
            Ok(CacheEntry::Data(data))
        }
    }
}

/// Accept only a complete verified graph. No recursion, network, or writes.
pub fn closure(roots: &[&str], dir: &Path) -> Result<BTreeMap<String, VerifiedNarInfo>, String> {
    walk(roots, &[dir], None)
}

/// Report only the names reached from trusted roots via verified edges.
/// Discard all names on error and never expose an incomplete closure.
pub fn missing(roots: &[&str], dir: &Path) -> Result<BTreeSet<String>, String> {
    needed(roots, &[dir])
}

/// Only verified records may extend this list beyond the requested roots.
pub(crate) fn needed(roots: &[&str], dirs: &[&Path]) -> Result<BTreeSet<String>, String> {
    let mut names = BTreeSet::new();
    walk(roots, dirs, Some(&mut names))?;
    Ok(names)
}

/// Return the signed portion of a graph. Callers must treat every absent
/// root or edge as incomplete, and may never use this for installation.
pub(crate) fn partial(
    roots: &[&str],
    dirs: &[&Path],
) -> Result<BTreeMap<String, VerifiedNarInfo>, String> {
    walk(roots, dirs, Some(&mut BTreeSet::new()))
}

fn walk(
    roots: &[&str],
    dirs: &[&Path],
    mut missing: Option<&mut BTreeSet<String>>,
) -> Result<BTreeMap<String, VerifiedNarInfo>, String> {
    if dirs.is_empty()
        || roots.is_empty()
        || roots.len() > MAX_PATHS
        || !roots.iter().all(|p| catalog::store_path(p))
    {
        return Err("invalid store roots".into());
    }
    let mut pending: BTreeSet<String> = roots.iter().map(|p| p.to_string()).collect();
    // Count full store paths, including missing ones, once even if they
    // share a filename or several verified parents refer to the same child.
    let mut seen = pending.clone();
    let mut verified = BTreeMap::new();
    let mut total = 0;
    while let Some(path) = pending.pop_first() {
        let hash = &path["/nix/store/".len()..][..32];
        let name = format!("{hash}.narinfo");
        let context = |reason| cache_error(roots, &path, reason);
        let mut found = None;
        for dir in dirs {
            let record = dir.join(&name);
            match lookup(&record, "narinfo", MAX_RECORD).map_err(context)? {
                CacheEntry::Data(bytes) => {
                    if found.is_some() {
                        return Err(context(format!("duplicate narinfo: {name}")));
                    }
                    found = Some((record, bytes));
                }
                CacheEntry::Absent(reason) if missing.is_none() => return Err(context(reason)),
                CacheEntry::Absent(_) => {}
            }
        }
        let Some((record, data)) = found else {
            if let Some(names) = missing.as_mut() {
                names.insert(name);
            }
            continue;
        };
        total += data.len();
        if total > MAX_METADATA {
            return Err("closure metadata size limit exceeded".into());
        }
        let info = verify(&path, &data)
            .map_err(|e| context(format!("invalid narinfo {}: {e}", record.display())))?;
        for next in &info.references {
            if seen.insert(next.clone()) {
                if seen.len() > MAX_PATHS {
                    return Err("closure path count limit exceeded".into());
                }
                pending.insert(next.clone());
            }
        }
        verified.insert(path, info);
    }
    Ok(verified)
}

#[cfg(test)]
mod tests {
    use super::*;
    const ROOT: &str = "/nix/store/y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p-ripgrep-15.2.0";
    const SAMPLE: &str =
        include_str!("../tests/fixtures/ripgrep/y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p.narinfo");

    #[test]
    fn checks_signature_and_all_bound_fields() {
        let info = verify(ROOT, SAMPLE.as_bytes()).unwrap();
        assert_eq!(info.references.len(), 3);
        assert!(verify(&ROOT.replace("ripgrep", "other"), SAMPLE.as_bytes()).is_err());
        for (old, new) in [
            ("7045840", "7045841"),
            ("1sdxrql", "1sdxqql"),
            ("J7cP", "J7cT"),
            ("-pcre2-10.49", "-pcre2-10.48"),
        ] {
            let bad = SAMPLE.replace(old, new);
            assert_eq!(
                verify(ROOT, bad.as_bytes()).unwrap_err(),
                "invalid Ed25519 signature"
            );
        }
    }

    #[test]
    fn rejects_ambiguous_or_unsafe_metadata() {
        for (old, new) in [
            ("cache.nixos.org-1:", "another-cache:"),
            ("URL: nar/", "URL: https://example.invalid/nar/"),
            ("URL: nar/", "URL: nar/../"),
            ("Compression: zstd", "Compression: xz"),
            ("NarSize: ", "NarSize: 1\nNarSize: "),
            ("NarSize: ", "NarSize: 0"),
            ("Sig: ", "Sig: x\nSig: "),
            ("References: ", "References: ../../out "),
            ("NarHash: sha256:1", "NarHash: sha256:9"),
            ("NarHash: sha256:", "NarHash: sha512:"),
            ("FileSize: ", "FileSize: -"),
            ("NarSize: 7045840", "NarSize: 18446744073709551616"),
            ("Sig: cache.nixos.org-1:", "Sig: cache.nixos.org-1:!"),
            ("Deriver: ", "Deriver: ../"),
            ("Deriver: ", "Unknown: extra\nDeriver: "),
            ("References: ", "References: bad\nReferences: "),
            ("Compression: zstd", "Compression: zstd\r"),
            ("FileHash: sha256:", "FileHash: sha512:"),
        ] {
            let bad = SAMPLE.replace(old, new);
            assert_ne!(bad, SAMPLE);
            assert!(verify(ROOT, bad.as_bytes()).is_err(), "{new:?}");
        }
    }

    #[test]
    fn rejects_truncation_missing_fields_and_ambiguous_references() {
        assert!(verify(ROOT, SAMPLE.trim_end().as_bytes()).is_err());
        assert!(verify(ROOT, b"\xff\n").is_err());
        for key in [
            "StorePath",
            "URL",
            "Compression",
            "NarHash",
            "NarSize",
            "FileHash",
            "FileSize",
            "Sig",
            "References",
        ] {
            let removed = SAMPLE
                .split_inclusive('\n')
                .filter(|line| !line.starts_with(&format!("{key}: ")))
                .collect::<String>();
            assert!(verify(ROOT, removed.as_bytes()).is_err(), "missing {key}");
        }
        let refs = SAMPLE
            .lines()
            .find_map(|line| line.strip_prefix("References: "))
            .unwrap();
        let names = refs.split(' ').collect::<Vec<_>>();
        for reordered in [
            format!("{} {} {}", names[0], names[0], names[2]),
            format!("{} {} {}", names[2], names[1], names[0]),
        ] {
            let bad = SAMPLE.replace(refs, &reordered);
            assert_eq!(
                verify(ROOT, bad.as_bytes()).unwrap_err(),
                "invalid, duplicate or unordered reference"
            );
        }
    }

    #[test]
    fn requires_a_real_root_and_visits_self_references_once() {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/ripgrep");
        let verified = closure(&[ROOT, ROOT], &dir).unwrap();
        assert_eq!(verified.len(), 8);
        assert!(verified.iter().any(|(path, p)| p.references.contains(path)));
        assert!(verified
            .values()
            .flat_map(|p| &p.references)
            .all(|p| verified.contains_key(p)));
        assert!(closure(&["/nix/store/../bad"], &dir).is_err());
        assert!(closure(&[], &dir).is_err());
    }
}
