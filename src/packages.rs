//! Structural validation of a trusted nit-lock-v1. The installer remains
//! responsible for authenticating the index and matching the complete lock.
use super::Unit;
use std::collections::{BTreeMap, BTreeSet};
use std::fs::File;
use std::io::Read;
use std::path::Path;

const MAX_BYTES: usize = 1 << 20;
const NIX32: &[u8] = b"0123456789abcdfghijklmnpqrsvwxyz";

pub(super) struct Lock {
    pub(super) text: String,
    paths: BTreeMap<String, String>,
    optional: BTreeSet<String>,
}

fn token(value: &str, extra: &[u8]) -> bool {
    (1..=128).contains(&value.len())
        && value.as_bytes()[0].is_ascii_alphanumeric()
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || extra.contains(&b))
}

/// Validate the two lists together. Only the required names become active.
fn required_names<'a>(
    names: &'a [String],
    optional: &[String],
) -> Result<BTreeSet<&'a str>, String> {
    if names.is_empty() {
        return Err("empty package selection".into());
    }
    let mut required = BTreeSet::new();
    for name in names {
        if !token(name, b"_-") {
            return Err(format!("invalid package name {name:?}"));
        }
        if !required.insert(name.as_str()) {
            return Err(format!("duplicate package selection {name:?}"));
        }
    }
    let mut extras = BTreeSet::new();
    for name in optional {
        if !token(name, b"_-") {
            return Err(format!("invalid optional package name {name:?}"));
        }
        if required.contains(name.as_str()) {
            return Err(format!("package {name:?} is both required and optional"));
        }
        if !extras.insert(name) {
            return Err(format!("duplicate optional package selection {name:?}"));
        }
    }
    Ok(required)
}

/// Extract package names for callers that assume x86_64-linux.
pub fn requests(input: &str) -> Result<BTreeSet<String>, String> {
    package_request(input, false).map(|request| request.names)
}

struct Request {
    system: String,
    names: BTreeSet<String>,
    platform: std::ops::Range<usize>,
}

/// Include the target so callers can select the right lock before it exists.
pub fn requests_with_system(input: &str) -> Result<(String, BTreeSet<String>), String> {
    package_request(input, true).map(|request| (request.system, request.names))
}

/// Change only the platform token in a validated, single-file personal project.
pub fn retarget(input: &str, target: &str) -> Result<String, String> {
    if !supported(target) {
        return Err(format!("unsupported package platform {target:?}"));
    }
    let before = package_request(input, true)?;
    let mut output = input.to_owned();
    output.replace_range(before.platform, target);
    let after = package_request(&output, true)?;
    if after.system != target || after.names != before.names {
        return Err("retarget changed the package request unexpectedly".into());
    }
    Ok(output)
}

fn supported(system: &str) -> bool {
    matches!(system, "x86_64-linux" | "aarch64-linux")
}

// Parsing the whole module first catches invalid trailing declarations without
// reading imports, selecting an existing lock, resolving commands or opening etc.
fn package_request(input: &str, with_system: bool) -> Result<Request, String> {
    use super::parser::{parse_with_package_span, Declaration};
    let (items, platform) = parse_with_package_span(input)?;
    let mut items = items.into_iter();
    if !matches!(
        items.next().map(|item| item.declaration),
        Some(Declaration::System(_))
    ) {
        return Err("expected system as the first declaration".into());
    }
    let mut request = None;
    for item in items {
        let error = |why: &str| format!("{}:{}: {why}", item.line, item.column);
        match item.declaration {
            Declaration::System(_) => return Err(error("duplicate system declaration")),
            Declaration::Import(_) => return Err(error("requests does not support imports")),
            Declaration::Unit(_) => (),
            Declaration::Packages {
                lock,
                system,
                names,
                optional,
            } => {
                if request.is_some() {
                    return Err(error("duplicate packages declaration"));
                }
                if with_system {
                    if lock != "catalog.lock" || !supported(&system) {
                        return Err(error(
                            "expected catalog.lock for x86_64-linux or aarch64-linux",
                        ));
                    }
                } else if lock != "catalog.lock" || system != "x86_64-linux" {
                    return Err(error("expected catalog.lock for x86_64-linux"));
                }
                let names = names.ok_or_else(|| error("expected explicit package list"))?;
                if names.len() + optional.len() > 128 {
                    return Err(error(
                        "expected at most 128 required and optional package names",
                    ));
                }
                required_names(&names, &optional).map_err(|why| error(&why))?;
                request = Some((system, names.into_iter().chain(optional).collect()));
            }
        }
    }
    let ((system, names), platform) = request
        .zip(platform)
        .ok_or("missing packages declaration")?;
    Ok(Request {
        system,
        names,
        platform,
    })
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
    pub(super) fn read(
        file: &Path,
        system: &str,
        names: Option<&[String]>,
        optional: Vec<String>,
    ) -> Result<Self, String> {
        if !supported(system) {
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
        // Project only after checking every row and the original count. The
        // source order is canonical, independent of the order in Nith.
        if let Some(names) = names {
            let selected = required_names(names, &optional)?;
            for name in names.iter().chain(&optional) {
                if !paths.contains_key(name) {
                    return Err(format!("package {name:?} absent from lock"));
                }
            }
            if selected.len() < paths.len() {
                paths.retain(|name, _| selected.contains(name.as_str()));
                let mut projected = format!(
                    "nit-lock-v1\tnit-index-v1\t{rev}\t{platform}\t{digest}\t{}\n",
                    paths.len()
                );
                for line in text.lines().skip(1) {
                    let (attr, _) = line.split_once('\t').unwrap();
                    if paths.contains_key(attr) {
                        projected.push_str(line);
                        projected.push('\n');
                    }
                }
                text = projected;
            }
        }
        Ok(Self {
            paths,
            text,
            optional: optional.into_iter().collect(),
        })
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
        if packages.optional.contains(attr) {
            return Err(format!(
                "{field}: package {attr:?} is in the catalogue but missing from the boot list. Move it from optional to the first package list"
            ));
        }
        let path = packages
            .paths
            .get(attr)
            .ok_or_else(|| format!("{field}: package {attr:?} absent from lock"))?;
        *arg = format!("{path}/bin/{program}");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::retarget;

    #[test]
    fn retarget_preserves_every_other_byte() {
        let project = |system: &str| {
            format!(
                "# Пример packages \"catalog.lock\" \"x86_64-linux\" [hello]\r\n\
                 system {{ hostname = \"aarch64-linux\" init = ninit }}\r\n\
                 service test {{ exec = [\"/bin/echo\", \"ё\", \"x86_64-linux\"] }}\r\n\
                 packages\t\"catalog.lock\" # \"aarch64-linux\"\r\n\
                 \t\"{system}\"  [ripgrep]\r\n\
                 optional [jq] # x86_64-linux"
            )
        };
        let x86 = project("x86_64-linux");
        let arm = project("aarch64-linux");
        assert_eq!(retarget(&x86, "aarch64-linux").unwrap(), arm);
        assert_eq!(retarget(&arm, "x86_64-linux").unwrap(), x86);
        assert_eq!(retarget(&arm, "aarch64-linux").unwrap(), arm);
    }

    #[test]
    fn retarget_rejects_bad_requests_before_rewriting() {
        let valid = "system { hostname = \"vm\" init = ninit }\n\
                     packages \"catalog.lock\" \"x86_64-linux\" [hello]\n";
        assert!(retarget(valid, "riscv64-linux").is_err());
        assert!(retarget(&valid.replace("x86_64-linux", "other"), "aarch64-linux").is_err());
        for suffix in [
            "import \"other.nith\"",
            "packages \"catalog.lock\" \"aarch64-linux\" [jq]",
            "optional [hello]",
            "target boot {",
        ] {
            assert!(retarget(&format!("{valid}{suffix}"), "aarch64-linux").is_err());
        }
    }
}
