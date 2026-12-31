//! Compile-time adapter for the fixed, diskless source profile test.
use super::{
    bytes, command, context, nith, require, Draft, Pair, Target, ACTIVE, CATALOG, ENTRY, PACKAGES,
    ROOT, SCOPE, SERVICES,
};
use std::fs;
use std::io::{self, Write};
use std::path::Path;
use std::process::Command;

#[path = "project.rs"]
mod project;

#[cfg(target_arch = "aarch64")]
const TARGET: &str = "aarch64-linux";
#[cfg(target_arch = "x86_64")]
const TARGET: &str = "x86_64-linux";

fn machine() -> bool {
    #[cfg(target_arch = "x86_64")]
    return fs::read_to_string("/sys/class/dmi/id/product_name")
        .is_ok_and(|s| s.trim() == "NixithSourceLab1");
    #[cfg(target_arch = "aarch64")]
    return fs::read("/sys/firmware/devicetree/base/compatible")
        .is_ok_and(|s| s.split(|&v| v == 0).any(|p| p == b"linux,dummy-virt"));
}

pub(super) fn managed() -> bool {
    Path::new("/etc/nit/managed").is_file()
        && fs::read_to_string("/etc/nixith/platform").is_ok_and(|s| s.trim() == TARGET)
        && fs::read_to_string("/proc/cmdline")
            .is_ok_and(|s| s.split_whitespace().any(|w| w == "nixith.source-test=1"))
        && machine()
}

const SIGNED: &[&str] = &[
    "--index",
    "/etc/nit/index.tsv",
    "--index-key",
    "/etc/nit/index.pub",
    "--index-signature",
    "/etc/nit/index.sig",
    "--recipe",
    "/etc/nit/recipe.tsv",
    "--recipe-key",
    "/etc/nit/recipe.pub",
    "--recipe-signature",
    "/etc/nit/recipe.sig",
    "--inputs",
    "/input",
];

fn variants() -> io::Result<bool> {
    let path = Path::new("/etc/nit/variants");
    if !path.try_exists()? {
        return Ok(false);
    }
    require(
        bytes(path)? == b"xxd-render\n",
        "unexpected variant configuration",
    )?;
    Ok(true)
}

#[derive(Debug, PartialEq)]
enum Choice<'a> {
    Options(&'a Path),
    Project(&'a str),
}

#[derive(Debug, PartialEq)]
pub(super) struct Request<'a> {
    choice: Choice<'a>,
    required: Option<&'a str>,
}

// Only the explicit Nith and project forms can take a build constraint.
// In particular, never accept and ignore a constraint on an ordinary draft.
pub(super) fn request(args: &[String]) -> Option<Request<'_>> {
    let [action, kind, value, rest @ ..] = args else {
        return None;
    };
    if value.is_empty() || value.starts_with('-') {
        return None;
    }
    let choice = match kind.as_str() {
        "--options" => Choice::Options(Path::new(value)),
        "--project" => Choice::Project(value),
        _ => return None,
    };
    let required = match (action.as_str(), rest) {
        ("build-lock" | "plan" | "apply", []) => None,
        ("plan" | "apply", [flag, file])
            if flag == "--require-build-lock" && !file.is_empty() && !file.starts_with('-') =>
        {
            Some(file.as_str())
        }
        _ => return None,
    };
    Some(Request { choice, required })
}

impl Request<'_> {
    pub(super) fn prepare(self) -> io::Result<Draft> {
        match self.choice {
            Choice::Options(path) => prepare_bytes(&bytes(path)?, self.required),
            Choice::Project(name) => Ok(verified_project(name, self.required)?.0),
        }
    }
}

fn signed_plan(draft: &Draft, mode: &str, required: Option<&str>) -> io::Result<Vec<u8>> {
    // The helper sees one snapshot of the Nith request. Only nit reads the
    // optional constraint and it checks it before returning a selection.
    let mut command = Command::new("/bin/nit");
    command
        .arg("source-plan")
        .args(SIGNED)
        .args(["--nith-stdin", mode, "--binary", "hello"])
        .env_clear()
        .stdin(fs::File::open(draft.0.join("options.tsv"))?);
    if let Some(lock) = required {
        command.args(["--require-build-lock", lock]);
    }
    let result = command.output()?;
    let _ = io::stderr().write_all(&result.stderr);
    require(result.status.success(), "source selection failed")?;
    Ok(result.stdout)
}

pub(super) fn build_lock(selected: Pair, request: Option<Request<'_>>) -> io::Result<Vec<u8>> {
    let draft = match request {
        Some(choice) => choice.prepare()?,
        None => active_choice(selected)?.1,
    };
    signed_plan(&draft, "--print-build-lock", None)
}

// Derive the selection from one snapshot. Neither a package name from the
// caller nor the output of the planner is ever interpolated into a path.
fn prepare_bytes(source: &[u8], required: Option<&str>) -> io::Result<Draft> {
    require(
        bytes(Path::new("/etc/nit/mixed"))? == b"hello\n",
        "expected the signed mixed catalogue",
    )?;
    let draft = Draft::create(Path::new(ROOT))?;
    fs::write(draft.0.join("options.nith"), source)?;
    let choice = nith(&["source-options", &draft.path("options.nith")])?;
    let input = draft.0.join("options.tsv");
    fs::write(&input, choice.as_bytes())?;
    let selected = signed_plan(&draft, "--print-lock", required)?;
    let catalog = bytes(Path::new(CATALOG))?;
    let profile = if variants()? {
        if selected == bytes(Path::new("/etc/nit/hex.lock"))? {
            "/etc/nit/hex.nith"
        } else {
            require(
                selected == bytes(Path::new("/etc/nit/c.lock"))?,
                "unexpected variant selection",
            )?;
            "/etc/nit/c.nith"
        }
    } else if selected == catalog {
        "/etc/nit/header.nith"
    } else {
        require(
            selected == bytes(Path::new("/etc/nit/without-header.lock"))?,
            "unexpected component selection",
        )?;
        "/etc/nit/mixed.nith"
    };
    fs::write(draft.0.join(ENTRY), bytes(Path::new(profile))?)?;
    fs::write(draft.0.join("catalog.lock"), catalog)?;
    context::compile(&draft)?;
    require(
        selected == bytes(&draft.0.join("export/nit.lock"))?,
        "compiled profile differs from the signed source selection",
    )?;
    Ok(draft)
}

// Older mixed profiles have /etc/nit/mixed too, but no options marker.
fn configurable(variant: bool, component: bool) -> io::Result<(&'static str, &'static str)> {
    match (variant, component) {
        (true, false) => Ok(("xxd-render", "c_array")),
        (false, true) => Ok(("xxd-include", "header")),
        _ => Err(io::Error::other("expected one configurable source profile")),
    }
}

fn document(package: &str, flag: &str, target: &str, enabled: bool) -> String {
    format!(
        "source \"{package}\" {{ build_system = \"{target}\" system = \"{target}\" flags = {{ {flag} = {enabled} }} }}\n"
    )
}

fn unique_choice(active: &Target, choices: &[Target; 2]) -> io::Result<usize> {
    require(
        !active.lock.is_empty() && !active.plan.is_empty(),
        "empty active source pair",
    )?;
    let matches = choices
        .iter()
        .enumerate()
        .filter_map(|(i, target)| (target == active).then_some(i))
        .collect::<Vec<_>>();
    require(
        matches.len() == 1,
        "active pair has no unique source options",
    )?;
    Ok(matches[0])
}

// nith plan validates a full ninit snapshot. Any graph change emits rescan,
// even for inactive units. Start/stop observations may come from boot or holds;
// this command only observes them and never executes the proposed steps.
fn same_live_graph(reply: &str) -> io::Result<()> {
    let mut lines = reply.lines();
    let header = lines
        .next()
        .unwrap_or("")
        .split_whitespace()
        .collect::<Vec<_>>();
    let valid_header = matches!(header.as_slice(), ["revision", rev, scope]
        if !rev.is_empty() && rev.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-')
            && scope.starts_with(SCOPE));
    require(
        reply.ends_with('\n')
            && valid_header
            && lines.all(|line| {
                let fields = line.split_whitespace().collect::<Vec<_>>();
                matches!(fields.as_slice(), ["start" | "stop", name] if !name.is_empty())
            }),
        "loaded ninit graph differs from the active source profile",
    )
}

fn source_documents() -> io::Result<[String; 2]> {
    let component = Path::new("/etc/nit/header-options.nith").try_exists()?;
    let (package, flag) = configurable(variants()?, component)?;
    if component {
        require(
            !bytes(Path::new("/etc/nit/header-options.nith"))?.is_empty(),
            "missing component options marker",
        )?;
    }
    Ok([false, true].map(|enabled| document(package, flag, TARGET, enabled)))
}

fn active_choice(selected: Pair) -> io::Result<(String, Draft)> {
    let documents = source_documents()?;
    nit(&["verify"])?;
    let active = super::saved(selected)?;
    let mut drafts = Vec::new();
    for source in &documents {
        // Repeat parsing, signed source planning and compilation, using only
        // fixed candidates, never a document or filename from the user.
        drafts.push(prepare_bytes(source.as_bytes(), None)?);
    }
    let choices = [drafts[0].target()?, drafts[1].target()?];
    let chosen = unique_choice(&active, &choices)?;
    same_live_graph(&nith(&[
        "plan",
        "--socket",
        &format!("{SERVICES}/ctl"),
        &drafts[chosen].path(ACTIVE),
    ])?)?;
    require(
        super::current()? == selected && super::saved(selected)? == active,
        "source selection changed during options check",
    )?;
    Ok((documents[chosen].clone(), drafts.remove(chosen)))
}

pub(super) fn options(selected: Pair) -> io::Result<String> {
    Ok(active_choice(selected)?.0)
}

pub(super) fn save_source(name: &str, selected: Pair) -> io::Result<()> {
    project::validate_name(name)?;
    let (_, draft) = active_choice(selected)?;
    project::publish(Path::new(super::PROJECT), name, &project::contents(&draft)?)
}

fn verified_project(name: &str, required: Option<&str>) -> io::Result<(Draft, project::Files)> {
    let saved = project::read(Path::new(super::PROJECT), name)?;
    // Only the local, signed recipe and trusted templates may supply a
    // service graph. The saved files are a receipt, never new authorities.
    let document = source_documents()?
        .into_iter()
        .find(|text| text.as_bytes() == saved["options.nith"])
        .ok_or_else(|| io::Error::other("expected canonical options in a saved project"))?;
    let draft = prepare_bytes(document.as_bytes(), required)?;
    require(
        saved == project::contents(&draft)?,
        "saved project differs from the verified source selection",
    )?;
    Ok((draft, saved))
}

pub(super) fn export_source(name: &str) -> io::Result<Vec<u8>> {
    let (_, saved) = verified_project(name, None)?;
    project::bundle(&saved)
}

pub(super) fn import_source(name: &str, path: &Path) -> io::Result<()> {
    project::validate_name(name)?;
    let incoming = project::incoming(path)?;
    for document in source_documents()? {
        // Prefix matching merely identifies a candidate to recompile. No
        // bytes supplied by the sender reach the compiler or publication.
        if incoming.starts_with(&project::prefix(document.as_bytes())?) {
            let draft = prepare_bytes(document.as_bytes(), None)?;
            let trusted = project::contents(&draft)?;
            require(
                incoming == project::bundle(&trusted)?,
                "export differs from the verified source selection",
            )?;
            return project::publish(Path::new(super::PROJECT), name, &trusted);
        }
    }
    Err(io::Error::other(
        "unexpected source export format, platform or options",
    ))
}

#[cfg(test)]
mod options_tests {
    use super::*;

    #[test]
    fn constraints_require_an_explicit_source_choice() {
        for kind in ["--options", "--project"] {
            for action in ["apply", "plan", "build-lock"] {
                let mut args = vec![action.to_owned(), kind.to_owned(), "input".to_owned()];
                let parsed = request(&args).unwrap();
                assert_eq!(parsed.required, None);
                assert_eq!(
                    parsed.choice,
                    if kind == "--project" {
                        Choice::Project("input")
                    } else {
                        Choice::Options(Path::new("input"))
                    }
                );
                args.extend(["--require-build-lock".into(), "build lock".into()]);
                if action == "build-lock" {
                    assert!(request(&args).is_none());
                } else {
                    assert_eq!(request(&args).unwrap().required, Some("build lock"));
                }
                args.extend(["--require-build-lock".into(), "other".into()]);
                assert!(request(&args).is_none());
            }
        }
        for malformed in [
            "plan --options",
            "plan --project name --require-build-lock",
            "apply --require-build-lock file",
            "apply demo --require-build-lock file",
            "options --project sample",
            "export-source --options file",
            "apply --options --require-build-lock",
            "plan --options file --require-build-lock --options",
            "apply --options file --project sample",
        ] {
            let args = malformed.split(' ').map(str::to_owned).collect::<Vec<_>>();
            assert!(request(&args).is_none(), "{malformed}");
        }
    }

    #[test]
    fn only_dedicated_configurable_profiles() {
        assert_eq!(
            configurable(true, false).unwrap(),
            ("xxd-render", "c_array")
        );
        assert_eq!(
            configurable(false, true).unwrap(),
            ("xxd-include", "header")
        );
        assert!(configurable(false, false).is_err());
        assert!(configurable(true, true).is_err());
    }

    #[test]
    fn canonical_documents_for_both_platforms_and_flags() {
        let cases = [
            ("xxd-render", "c_array", "x86_64-linux", false, "source \"xxd-render\" { build_system = \"x86_64-linux\" system = \"x86_64-linux\" flags = { c_array = false } }\n"),
            ("xxd-render", "c_array", "x86_64-linux", true, "source \"xxd-render\" { build_system = \"x86_64-linux\" system = \"x86_64-linux\" flags = { c_array = true } }\n"),
            ("xxd-render", "c_array", "aarch64-linux", false, "source \"xxd-render\" { build_system = \"aarch64-linux\" system = \"aarch64-linux\" flags = { c_array = false } }\n"),
            ("xxd-render", "c_array", "aarch64-linux", true, "source \"xxd-render\" { build_system = \"aarch64-linux\" system = \"aarch64-linux\" flags = { c_array = true } }\n"),
            ("xxd-include", "header", "x86_64-linux", false, "source \"xxd-include\" { build_system = \"x86_64-linux\" system = \"x86_64-linux\" flags = { header = false } }\n"),
            ("xxd-include", "header", "x86_64-linux", true, "source \"xxd-include\" { build_system = \"x86_64-linux\" system = \"x86_64-linux\" flags = { header = true } }\n"),
            ("xxd-include", "header", "aarch64-linux", false, "source \"xxd-include\" { build_system = \"aarch64-linux\" system = \"aarch64-linux\" flags = { header = false } }\n"),
            ("xxd-include", "header", "aarch64-linux", true, "source \"xxd-include\" { build_system = \"aarch64-linux\" system = \"aarch64-linux\" flags = { header = true } }\n"),
        ];
        for (package, flag, target, enabled, expected) in cases {
            assert_eq!(document(package, flag, target, enabled), expected);
        }
    }

    #[test]
    fn selection_requires_one_complete_matching_pair() {
        let target = |lock: u8, plan: u8| Target {
            lock: vec![lock],
            plan: vec![plan],
        };
        let choices = [target(1, 2), target(3, 4)];
        assert_eq!(unique_choice(&target(1, 2), &choices).unwrap(), 0);
        assert_eq!(unique_choice(&target(3, 4), &choices).unwrap(), 1);
        for unknown in [
            target(1, 4),
            target(3, 2),
            Target {
                lock: vec![],
                plan: vec![],
            },
        ] {
            assert!(unique_choice(&unknown, &choices).is_err());
        }
        assert!(unique_choice(&target(1, 2), &[target(1, 2), target(1, 2)]).is_err());
        for empty in [
            Target {
                lock: vec![],
                plan: vec![],
            },
            Target {
                lock: vec![],
                plan: vec![2],
            },
            Target {
                lock: vec![1],
                plan: vec![],
            },
        ] {
            let matching = Target {
                lock: empty.lock.clone(),
                plan: empty.plan.clone(),
            };
            assert!(unique_choice(&empty, &[matching, target(3, 4)]).is_err());
        }
    }

    #[test]
    fn live_graph_requires_valid_scope_and_no_rescan() {
        assert!(same_live_graph("revision a1-b2 user@demo:123\n").is_ok());
        assert!(same_live_graph("revision a1 user@demo:1\nstart boot\nstop worker\n").is_ok());
        for bad in [
            "",
            "revision a1 user@demo:1",
            "revision a1 system\n",
            "revision nonsense user@demo:1\n",
            "revision a1 user@demo:1\nrescan\n",
            "revision a1 user@demo:1\nstart\n",
            "revision a1 user@demo:1\nunknown unit\n",
        ] {
            assert!(same_live_graph(bad).is_err(), "{bad:?}");
        }
    }
}

pub(super) fn nit(args: &[&str]) -> io::Result<String> {
    match args {
        ["list", "--lock", _] => return command("/bin/nit", args),
        ["plan" | "select" | "switch", _] | ["verify"] => {}
        _ => return Err(io::Error::other("unknown source profile operation")),
    }
    let mut request = vec!["source-profile", "--root", PACKAGES];
    request.extend_from_slice(SIGNED);
    request.extend_from_slice(&[
        "--build-system",
        TARGET,
        "--system",
        TARGET,
        "--package",
        if variants()? {
            "xxd-render"
        } else {
            "xxd-include"
        },
    ]);
    if Path::new("/etc/nit/mixed").try_exists()? {
        if fs::read("/etc/nit/mixed")? != b"hello\n" {
            return Err(io::Error::other("unexpected binary selection"));
        }
        request.extend_from_slice(&["--binary", "hello", "--cache", "/input/cache"]);
    }
    request.push("--");
    request.extend_from_slice(args);
    command("/bin/nit", &request)
}
