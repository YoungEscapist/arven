//! Installed Workstation only. A fixed, unprivileged Rattle checker reads
//! numeric labels on stdin. The request being inspected is never executed.
use super::{cases, cross_check, Batch, Policy, Result, BAD};
use crate::proposal;
use std::fs;
use std::os::unix::fs::MetadataExt;
use std::path::Path;

pub(crate) const HELP: &str = "doas-rs audit-self [[--nith] FILE]\n\
    Compare Rust and Rattle for this UID. Omit FILE for the installed plan.\n\
doas-rs audit-self --compare [--nith] FILE\n\
doas-rs audit-self --between-nith BEFORE AFTER\n\
    Compare outcomes for this UID without running any command.\n\
doas-rs audit-self --changes --compare [--nith] FILE\n\
doas-rs audit-self --changes --between-nith BEFORE AFTER\n\
    Also show changed commands and arguments listed for this UID.\n\
doas-rs audit-self --request --compare [--nith] FILE -- /PATH [ARG ...]\n\
doas-rs audit-self --request --between-nith BEFORE AFTER -- /PATH [ARG ...]\n\
    Check one request on both sides. Other rule changes do not affect its status.\n\
    Only --changes prints commands and arguments.\n\
    Exit 0 for a successful audit or matching provider and outcomes.\n\
    Exit 1 for a change, 2 for invalid input, errors or engine mismatch.";
const ENGINE: &str = "/libexec/nixith/access-rattle";

pub(crate) fn arguments(args: &[String]) -> Result<proposal::Source<'_>> {
    let (source, extra) = proposal::arguments(args)?;
    if !extra.is_empty() {
        return Err("invalid request, use --help".into());
    }
    Ok(source)
}

pub(crate) enum View<'a> {
    Summary,
    Changes,
    Request(&'a [String]),
}

pub(crate) fn comparison(args: &[String]) -> Result<Option<(proposal::Comparison<'_>, View<'_>)>> {
    let bad = "invalid request, use --help";
    let (args, flag) = match args {
        [flag, tail @ ..] if matches!(flag.as_str(), "--changes" | "--request") => {
            (tail, Some(flag.as_str()))
        }
        _ => (args, None),
    };
    let pair = match args {
        [op, tail @ ..] if op == "--compare" => {
            let pair = proposal::comparison(tail)?;
            if pair.before.is_some() {
                return Err(bad.into());
            }
            pair
        }
        [op, ..] if op == "--between-nith" => proposal::comparison(args)?,
        _ if flag.is_some() => return Err(bad.into()),
        _ => return Ok(None),
    };
    let view = match (flag, pair.request) {
        (None, None) => View::Summary,
        (Some("--changes"), None) => View::Changes,
        (Some("--request"), Some(argv)) => {
            if !argv.first().is_some_and(|path| path.starts_with('/')) {
                return Err("expected an absolute command path".into());
            }
            View::Request(argv)
        }
        _ => return Err(bad.into()),
    };
    Ok(Some((pair, view)))
}

pub(crate) fn compare(
    before: &Policy,
    after: &Policy,
    uid: u32,
    view: View<'_>,
) -> Result<(u8, String)> {
    let program = checker()?;
    match view {
        View::Summary => super::compare::check(before, after, uid, program),
        View::Changes => super::compare::check_changes(before, after, uid, program),
        View::Request(argv) => super::compare::check_request(before, after, uid, program, argv),
    }
}

fn report(policy: &Policy, uid: u32, batch: &Batch) -> String {
    let [disabled, absent, unlisted, arguments, explicit, authenticate] = batch.counts;
    let deny = disabled + absent + unlisted + arguments + explicit;
    let checks = batch.paths.len() * batch.vectors.len();
    let provider = &policy.provider;
    let rules = policy.rules_for_uid(uid).count();
    format!(
        "Simulation only  uid={uid}  provider={provider}  rules={rules}\n\
         Rust + Rattle  checks={checks}  differences=0\n\
         authenticate={authenticate}  deny={deny}\n\
         explicit={explicit}  arguments={arguments}  unlisted={unlisted}\n\
         absent={absent}  disabled={disabled}"
    )
}

fn checker() -> Result<&'static Path> {
    let path = Path::new(ENGINE);
    let unavailable = "access audit unavailable in this session";
    let status = fs::read_to_string("/proc/self/status").map_err(|_| unavailable)?;
    if !status.lines().any(|s| s == "NoNewPrivs:\t1") {
        return Err(unavailable.into());
    }
    for component in path.ancestors() {
        let meta = fs::symlink_metadata(component).map_err(|_| unavailable)?;
        let valid = if component == path {
            meta.is_file() && meta.nlink() == 1 && meta.mode() & 0o7777 == 0o755
        } else {
            meta.is_dir()
        };
        if !valid || meta.uid() != 0 || meta.mode() & 0o022 != 0 {
            return Err(unavailable.into());
        }
    }
    Ok(path)
}

pub(crate) fn check(policy: &Policy, uid: u32) -> Result<String> {
    let engine = checker()?;
    let batch = cases(policy, uid)?;
    cross_check(&batch, engine).map_err(|_| BAD)?;
    Ok(report(policy, uid, &batch))
}

#[cfg(test)]
mod tests {
    use super::*;
    const PASSWD: &[u8] = b"root:x:0:0::/:/bin/false\ndemo:x:1000:1000::/:/bin/false\nanna:x:1001:1001::/:/bin/false\nthird:x:1002:1002::/:/bin/false\n";
    const NITH: &[u8] = br#"system {
        hostname = "audit" init = ninit etc = ["passwd"]
        access = {
            provider = doas-rs
            permit = [
                ["demo", "root", "/bin/id", "-u"],
                ["anna", "root", "/bin/id", "private-arg"],
                ["anna", "root", "/bin/other"]
            ]
            deny = [["demo", "root", "/bin/sh"]]
        }
    }"#;

    #[test]
    fn one_uid_at_a_time_even_for_a_shared_command() {
        let policy = proposal::from_entry(NITH, PASSWD).unwrap();
        let executable = std::env::var_os("ACCESS_RATTLE").expect("set ACCESS_RATTLE");
        for (uid, expected, requested) in [
            (1000, [0, 0, 3, 4, 1, 1], 9),
            (1001, [0, 0, 3, 4, 0, 2], 9),
            (1002, [0, 1, 0, 0, 0, 0], 1),
        ] {
            let b = cases(&policy, uid).unwrap();
            assert_eq!(b.counts, expected);
            cross_check(&b, &Path::new(&executable).canonicalize().unwrap()).unwrap();
            let text = report(&policy, uid, &b);
            assert!(text.contains(&format!("checks={requested}  differences=0")));
            for secret in ["demo", "anna", "/bin/", "private-arg", "third"] {
                assert!(!b.input.contains(secret) && !text.contains(secret));
            }
        }
        let other = cases(&policy, 1002).unwrap();
        assert_eq!(other.input, "review 1 0 0\n");
        assert!(report(&policy, 1002, &other).contains("rules=0"));
    }

    #[test]
    fn no_requests_or_extra_paths_in_audit_mode() {
        for (words, valid) in [
            ("plan", true),
            ("--nith example.nith", true),
            ("--nith", false),
            ("--nith --help", false),
            ("a b", false),
            ("plan -- /bin/id", false),
            ("--nith a -- /bin/sh", false),
            ("--between-nith a b", false),
        ] {
            let args = words.split(' ').map(str::to_owned).collect::<Vec<_>>();
            assert_eq!(arguments(&args).is_ok(), valid, "{words}");
        }
    }
}
