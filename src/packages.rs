//! Structural validation of a trusted nit-lock-v1. The installer remains
//! responsible for authenticating the index and matching the complete lock.
use super::parser::{ListSpans, PackageSpans};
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
    package_request(input, Entry::X86).map(|request| request.all_names())
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Entry {
    X86,
    System,
    User,
}

struct Request {
    system: String,
    required: BTreeSet<String>,
    optional: BTreeSet<String>,
    spans: PackageSpans,
}

impl Request {
    fn all_names(mut self) -> BTreeSet<String> {
        self.required.append(&mut self.optional);
        self.required
    }
}

/// Collect the full package set before selecting a platform or opening a catalogue.
pub fn user_requests(input: &str) -> Result<BTreeSet<String>, String> {
    package_request(input, Entry::User).map(Request::all_names)
}

/// Keep each name's declared role when a caller must distinguish active programs
/// from the rest of the catalogue before a lock exists.
pub fn user_request_roles(input: &str) -> Result<BTreeMap<String, &'static str>, String> {
    let request = package_request(input, Entry::User)?;
    let required = request.required.into_iter().map(|name| (name, "required"));
    let optional = request.optional.into_iter().map(|name| (name, "optional"));
    Ok(required.chain(optional).collect())
}

/// Include the target so callers can select the right lock before it exists.
pub fn requests_with_system(input: &str) -> Result<(String, BTreeSet<String>), String> {
    let request = package_request(input, Entry::System)?;
    Ok((request.system.clone(), request.all_names()))
}

/// Change only the platform token in a validated, single-file personal project.
pub fn retarget(input: &str, target: &str) -> Result<String, String> {
    if !supported(target) {
        return Err(format!("unsupported package platform {target:?}"));
    }
    let before = package_request(input, Entry::System)?;
    let mut output = input.to_owned();
    output.replace_range(before.spans.platform, target);
    let after = package_request(&output, Entry::System)?;
    if after.system != target
        || after.required != before.required
        || after.optional != before.optional
    {
        return Err("retarget changed the package request unexpectedly".into());
    }
    Ok(output)
}

/// Materialize the native platform of a single-file user profile. The
/// complete graph and catalogue are checked during export, before activation.
pub fn user_source(input: &str, target: &str) -> Result<String, String> {
    if !supported(target) {
        return Err(format!("unsupported package platform {target:?}"));
    }
    let request = package_request(input, Entry::User)?;
    let mut output = input.to_owned();
    output.replace_range(request.spans.platform, target);
    if output.len() > 2 * MAX_BYTES {
        return Err("materialized source exceeds the 2 MiB limit".into());
    }
    Ok(output)
}

// Deleted syntax can contain comments and mixed line endings. Preserve both,
// including '#' inside comment text, without interpreting them as list tokens.
fn erase(output: &mut String, span: std::ops::Range<usize>) {
    let mut kept = String::new();
    for line in output[span.clone()].split_inclusive(['\r', '\n']) {
        if !kept.is_empty() && line.trim_matches([' ', '\t']).is_empty() {
            // Keep the indentation of the next retained item on its own line.
            kept.push_str(line);
        } else if let Some((prefix, comment)) = line.split_once('#') {
            kept.push_str(&prefix[prefix.trim_end_matches([' ', '\t']).len()..]);
            kept.push('#');
            kept.push_str(comment);
        } else {
            kept.push_str(&line[line.trim_end_matches(['\r', '\n']).len()..]);
        }
    }
    output.replace_range(span, &kept);
}

// At least one name survives. Delete runs from right to left so original offsets
// remain valid, consuming just one adjacent comma per removed name.
fn retain_names(output: &mut String, list: &ListSpans, keep: &BTreeSet<String>) {
    let items = &list.items;
    let mut end = items.len();
    while end > 0 {
        let mut start = end;
        while start > 0 && !keep.contains(&output[items[start - 1].0.clone()]) {
            start -= 1;
        }
        if start != end {
            let span = if end < items.len() {
                items[start].0.start..items[end].0.start
            } else {
                items[start - 1].1..items[end - 1].0.end
            };
            erase(output, span);
        }
        end = start.saturating_sub(1);
    }
}

/// Edit only a personal project's package lists. The supplied lock, service
/// dependencies and installed packages are deliberately outside this operation.
pub fn edit_packages(input: &str, action: &str, names: &[String]) -> Result<String, String> {
    edit(input, action, names, Entry::System)
}

pub fn edit_user_packages(input: &str, action: &str, names: &[String]) -> Result<String, String> {
    edit(input, action, names, Entry::User)
}

fn edit(input: &str, action: &str, names: &[String], entry: Entry) -> Result<String, String> {
    let forget = entry == Entry::User && action == "forget";
    if !(matches!(action, "add" | "remove") || forget) || names.is_empty() || names.len() > 128 {
        let actions = if entry == Entry::User {
            "add, remove or forget"
        } else {
            "add or remove"
        };
        return Err(format!(
            "expected {actions} followed by 1 to 128 package names"
        ));
    }
    let mut request = package_request(input, entry)?;
    let mut seen = BTreeSet::new();
    let mut append = Vec::new();
    for name in names {
        if !token(name, b"_-") {
            return Err(format!("invalid package name {name:?}"));
        }
        if !seen.insert(name) {
            return Err(format!("duplicate package argument {name:?}"));
        }
        if forget {
            if !request.required.remove(name) && !request.optional.remove(name) {
                return Err(format!("package {name:?} is not declared"));
            }
        } else if action == "add" {
            if request.required.insert(name.clone()) {
                request.optional.remove(name);
                append.push(name.as_str());
            }
        } else if request.required.remove(name) {
            request.optional.insert(name.clone());
            append.push(name.as_str());
        } else if !request.optional.contains(name) {
            return Err(format!("package {name:?} is not declared"));
        }
    }
    if request.required.is_empty() {
        return Err("cannot remove the last required package".into());
    }
    if request.required.len() + request.optional.len() > 128 {
        return Err("expected at most 128 required and optional package names".into());
    }
    let mut output = input.to_owned();
    if !forget && append.is_empty() {
        return Ok(output);
    }
    let required = &request.spans.required;
    let optional = &request.spans.optional;
    let extra = append.join(", ");
    // Edit the later list first. Insert after the last name, before any comment.
    if action == "remove" {
        if let Some((last, _)) = optional.items.last() {
            output.insert_str(last.end, &format!(", {extra}"));
        } else {
            output.insert_str(required.end, &format!(" optional [{extra}]"));
        }
    } else if !optional.items.is_empty() {
        if request.optional.is_empty() {
            erase(&mut output, required.end..optional.end);
        } else {
            retain_names(&mut output, optional, &request.optional);
        }
    }
    if action == "add" {
        output.insert_str(required.items.last().unwrap().0.end, &format!(", {extra}"));
    } else {
        retain_names(&mut output, required, &request.required);
    }
    let after = package_request(&output, entry)?;
    if after.system != request.system
        || after.required != request.required
        || after.optional != request.optional
    {
        return Err("unexpected change to the package declaration".into());
    }
    Ok(output)
}

fn supported(system: &str) -> bool {
    matches!(system, "x86_64-linux" | "aarch64-linux")
}

// Parsing the whole module first catches invalid trailing declarations without
// reading imports, selecting an existing lock, resolving commands or opening etc.
fn package_request(input: &str, entry: Entry) -> Result<Request, String> {
    use super::parser::{parse_with_package_span, Declaration};
    let (items, spans) = parse_with_package_span(input)?;
    if entry == Entry::User
        && !matches!(
            items.first().map(|item| &item.declaration),
            Some(Declaration::Packages { .. })
        )
    {
        return Err("expected packages as the first user profile declaration".into());
    }
    let mut items = items.into_iter();
    if entry != Entry::User
        && !matches!(
            items.next().map(|item| item.declaration),
            Some(Declaration::System(_))
        )
    {
        return Err("expected system as the first declaration".into());
    }
    let mut request = None;
    for item in items {
        let error = |why: &str| format!("{}:{}: {why}", item.line, item.column);
        match item.declaration {
            Declaration::System(_) if entry == Entry::User => {
                return Err(error("user profiles cannot declare system settings"));
            }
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
                if entry == Entry::User {
                    if lock != "catalog.lock" || system != "native" {
                        return Err(error("expected catalog.lock for native"));
                    }
                } else if entry == Entry::System {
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
                request = Some((
                    system,
                    names.into_iter().collect(),
                    optional.into_iter().collect(),
                ));
            }
        }
    }
    let ((system, required, optional), spans) =
        request.zip(spans).ok_or("missing packages declaration")?;
    Ok(Request {
        system,
        required,
        optional,
        spans,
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
    use super::{edit_packages, retarget};

    fn edit(input: &str, action: &str, names: &[&str]) -> Result<String, String> {
        let args = names
            .iter()
            .map(|name| name.to_string())
            .collect::<Vec<_>>();
        edit_packages(input, action, &args)
    }

    fn project(lists: &str) -> String {
        format!(
            "# пакеты [jq] optional [пример]\r\n\
             system {{ hostname = \"vm\" init = ninit }}\r\n\
             packages \"catalog.lock\" \"aarch64-linux\" {lists} # пакет jq\r\n\
             service note {{ exec = [\"/bin/echo\", \"[jq] optional [fd]\"] }}\r\n\
             target boot {{ requires = [note] }}"
        )
    }

    #[test]
    fn moves_follow_argument_order_and_preserve_unrelated_source() {
        let src = project("[rg, jq, fd, hello, tree] optional [other]");
        let args = ["tree", "rg", "fd", "hello", "other"];
        let left = edit(&src, "remove", &args).unwrap();
        assert_eq!(left, project("[jq] optional [other, tree, rg, fd, hello]"));
        assert_eq!(edit(&left, "remove", &args).unwrap(), left);
        let args = ["rg", "jq", "tree", "fresh", "hello"];
        let added = edit(&left, "add", &args).unwrap();
        assert_eq!(
            added,
            project("[jq, rg, tree, fresh, hello] optional [other, fd]")
        );
        assert_eq!(edit(&added, "add", &args).unwrap(), added);
    }

    #[test]
    fn creates_and_removes_optional_and_handles_x86() {
        let input = |names| project(names).replace("aarch64-linux", "x86_64-linux");
        let src = input("[  ripgrep,\tjq  ]");
        let smaller = edit(&src, "remove", &["jq"]).unwrap();
        assert_eq!(smaller, input("[  ripgrep  ] optional [jq]"));
        assert_eq!(
            edit(&smaller, "add", &["jq"]).unwrap(),
            input("[  ripgrep, jq  ]")
        );
        assert_eq!(
            edit(&src, "add", &["9test", "My_App-2"]).unwrap(),
            input("[  ripgrep,\tjq, 9test, My_App-2  ]")
        );
    }

    #[test]
    fn comments_and_mixed_line_endings_survive_even_when_optional_disappears() {
        let text = project("[a, # один , ]\r\n  b, # два\n  c, d] # базовые\r\noptional # три\r\n[e, # # четыре\r\n f]");
        assert_eq!(edit(&text, "remove", &["a", "c"]).unwrap(),
                   project("[ # один , ]\r\n  b, # два\n  d] # базовые\r\noptional # три\r\n[e, # # четыре\r\n f, a, c]"));
        assert_eq!(edit(&text, "add", &["e", "f"]).unwrap(),
                   project("[a, # один , ]\r\n  b, # два\n  c, d, e, f] # базовые\r\n # три\r\n # # четыре\r\n"));
        assert_eq!(edit(&text, "add", &["a", "b"]).unwrap(), text);
    }

    #[test]
    fn rejects_inconsistent_requests_and_invalid_actions() {
        let src = project("[a, b] optional [c]");
        for (action, names) in [
            ("add", &[][..]),
            ("remove", &[]),
            ("install", &["a"]),
            ("forget", &["c"]),
            ("add", &["a", "a"]),
            ("remove", &["b", "b"]),
            ("remove", &["a", "b"]),
            ("remove", &["a", "missing"]),
            ("add", &["a.b"]),
            ("add", &["_name"]),
            ("add", &["-name"]),
            ("add", &["a, b"]),
            ("add", &["тест"]),
            ("add", &["a\nb"]),
        ] {
            assert!(edit(&src, action, names).is_err(), "{action} {names:?}");
        }
        for input in [
            project(""),
            project("[]"),
            project("[a] optional [a]"),
            src.replace("aarch64-linux", "other"),
            src.replace("catalog.lock", "nit.lock"),
            format!("{src}\nimport \"sub.nith\""),
            format!("{src}\npackages \"catalog.lock\" \"x86_64-linux\" [a]"),
            format!("{src}\ntarget bad {{"),
        ] {
            assert!(edit(&input, "add", &["a"]).is_err());
        }
    }

    #[test]
    fn declaration_limit_counts_both_lists_after_edits() {
        let names = (0..127).map(|id| format!("n{id}")).collect::<Vec<_>>();
        let src = project(&format!("[{}] optional [z]", names.join(", ")));
        assert!(edit(&src, "add", &["another"]).is_err());
        assert!(edit(&src, "add", &["z"]).is_ok());
        assert!(edit(&src, "remove", &["n3"]).is_ok());
        assert!(edit(&project("[a]"), "add", &[&"z".repeat(128)]).is_ok());
        assert!(edit(&project("[a]"), "add", &[&"z".repeat(129)]).is_err());
    }

    #[test]
    fn native_profile_only_materializes_the_platform_token() {
        let src = "# Выбор \"native\"\r\npackages \"catalog.lock\" # \"native\"\n\
                   \"native\" [one] optional [other]\r\n\
                   service task { exec = [\"/bin/echo\", \"native\"] }\ntarget boot {}";
        for system in ["x86_64-linux", "aarch64-linux"] {
            let expected = src.replace("\"native\" [one]", &format!("\"{system}\" [one]"));
            assert_eq!(super::user_source(src, system).unwrap(), expected);
            assert!(super::user_source(&expected, system).is_err());
        }
        let args = ["other".to_string()];
        let edited = super::edit_user_packages(src, "add", &args).unwrap();
        assert_eq!(
            edited,
            src.replace("[one] optional [other]", "[one, other]")
        );
        assert_eq!(
            super::edit_user_packages(&edited, "remove", &args).unwrap(),
            src
        );
        assert!(super::user_source(src, "native").is_err());
        assert!(super::user_source(src, "riscv64-linux").is_err());
    }

    #[test]
    fn forget_removes_arbitrary_runs_from_both_lists_without_reordering() {
        let header = "packages \"catalog.lock\" \"native\"";
        let src = format!("{header} [three, one, two] optional [z, x, y]\ntarget boot {{}}");
        let names = ["three", "one", "two", "z", "x", "y"];
        for mask in 1..1 << names.len() {
            let mut drop = Vec::new();
            let mut required = Vec::new();
            let mut optional = Vec::new();
            for (i, name) in names.iter().enumerate() {
                if mask & (1 << i) != 0 {
                    drop.push(name.to_string());
                } else if i < 3 {
                    required.push(*name);
                } else {
                    optional.push(*name);
                }
            }
            drop.reverse();
            let result = super::edit_user_packages(&src, "forget", &drop);
            if required.is_empty() {
                assert!(result.unwrap_err().contains("last required"));
                continue;
            }
            let mut expected = format!("{header} [{}]", required.join(", "));
            if !optional.is_empty() {
                expected.push_str(&format!(" optional [{}]", optional.join(", ")));
            }
            expected.push_str("\ntarget boot {}");
            assert_eq!(result.unwrap(), expected, "forget {drop:?}");
        }
    }

    #[test]
    fn forgetting_preserves_comments_line_endings_and_service_text() {
        let header = "packages \"catalog.lock\" \"native\" ";
        let tail = " # конец\r\nservice note { exec = [\"/bin/echo\", \"optional [y]\"] }";
        let src = format!(
            "{header}[a, # один , ]\r\n  b, # два\n  c, d] # базовые\r\noptional # три\r\n[e, # # четыре\r\n f]{tail}"
        );
        let args = ["a", "c", "e", "f"].map(String::from);
        let text = super::edit_user_packages(&src, "forget", &args).unwrap();
        assert_eq!(
            text,
            format!("{header}[ # один , ]\r\n  b, # два\n  d] # базовые\r\n # три\r\n # # четыре\r\n{tail}")
        );
    }

    #[test]
    fn native_profile_requests_include_optional_programs_in_byte_order() {
        let src = "# optional [absent]\r\npackages \"catalog.lock\" \"native\" [one, X] \
                   optional [other, 9a, My_App-2]\ntarget boot {}";
        let names = super::user_requests(src).unwrap();
        assert_eq!(
            names.into_iter().collect::<Vec<_>>(),
            ["9a", "My_App-2", "X", "one", "other"]
        );
        let roles = super::user_request_roles(src).unwrap();
        assert_eq!(
            roles
                .iter()
                .map(|(name, role)| (name.as_str(), *role))
                .collect::<Vec<_>>(),
            [
                ("9a", "optional"),
                ("My_App-2", "optional"),
                ("X", "required"),
                ("one", "required"),
                ("other", "optional"),
            ]
        );
    }

    #[test]
    fn profile_grammar_stays_separate_from_system_requests() {
        let src = "packages \"catalog.lock\" \"native\" [one]\ntarget boot {}";
        let args = ["two".to_string()];
        assert!(edit_packages(src, "add", &args).is_err());
        assert!(retarget(src, "x86_64-linux").is_err());
        assert!(super::requests_with_system(src).is_err());
        for text in [
            project("[one]"),
            src.replace("catalog.lock", "other.lock"),
            src.replace(" [one]", ""),
            format!("target pre {{}}\n{src}"),
            format!("{src}\nimport \"more.nith\""),
            format!("{src}\nsystem {{ hostname = \"vm\" init = ninit }}"),
            format!("{src}\n{src}"),
        ] {
            assert!(super::user_requests(&text).is_err());
            assert!(super::user_request_roles(&text).is_err());
            assert!(super::user_source(&text, "aarch64-linux").is_err());
            assert!(super::edit_user_packages(&text, "add", &args).is_err());
        }
    }

    #[test]
    fn native_profile_checks_size_after_platform_expansion() {
        let mut src = String::from("packages \"catalog.lock\" \"native\" [one]\n#");
        let extra = "aarch64-linux".len() - "native".len();
        let limit = 2 * super::MAX_BYTES;
        src.push_str(&"x".repeat(limit - src.len() - extra));
        assert_eq!(
            super::user_source(&src, "aarch64-linux").unwrap().len(),
            limit
        );
        src.push('x');
        assert!(super::user_source(&src, "aarch64-linux").is_err());
        assert_eq!(
            super::user_source(&src, "x86_64-linux").unwrap().len(),
            limit
        );
    }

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
