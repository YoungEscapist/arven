//! Serial protocol of the diskless Access Lab inspector. The submitted
//! account, source text and requested arguments must never reach stdout.
use super::{audit, nith_access, proposal, read, Policy};
use std::collections::BTreeSet;
use std::fs;
use std::io::Write;
use std::path::Path;

const UID: u32 = 1000;
const BAD: &str = "invalid review request";
type Result<T> = std::result::Result<T, String>;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    Review,
    Compare,
    Audit,
    AuditDiff,
    AuditCompare,
}

impl Mode {
    fn has_pair(self) -> bool {
        matches!(self, Self::Compare | Self::AuditDiff | Self::AuditCompare)
    }
}

struct Request {
    mode: Mode,
    passwd: Vec<u8>,
    argv: Vec<String>,
}

fn request(data: &[u8]) -> Result<Request> {
    let line = std::str::from_utf8(data)
        .map_err(|_| BAD)?
        .strip_suffix('\0')
        .ok_or(BAD)?;
    let mut parts = line.split('\0');
    if parts.next() != Some("nith-review-1") {
        return Err(BAD.into());
    }
    let mode = match parts.next() {
        Some("review") => Mode::Review,
        Some("compare") => Mode::Compare,
        Some("audit") => Mode::Audit,
        Some("audit-diff") => Mode::AuditDiff,
        Some("audit-compare") => Mode::AuditCompare,
        _ => return Err(BAD.into()),
    };
    let login = parts.next().ok_or(BAD)?;
    if login.is_empty()
        || login.len() > 32
        || !login.as_bytes()[0].is_ascii_lowercase()
        || matches!(login, "root" | "nobody" | "nogroup")
        || !login
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || matches!(b, b'-' | b'_'))
    {
        return Err(BAD.into());
    }
    // A private synthetic account table models the setup wizard's one login.
    // It never replaces /etc/passwd or changes the review process's UID.
    let passwd =
        format!("root:x:0:0::/:/bin/false\n{login}:x:{UID}:{UID}::/:/bin/false\n").into_bytes();
    if nith_access::accounts(&passwd)?.get(login) != Some(&UID) {
        return Err(BAD.into());
    }
    let argv: Vec<_> = parts.take(18).map(str::to_owned).collect();
    if (matches!(mode, Mode::Audit | Mode::AuditDiff) && !argv.is_empty())
        || (mode == Mode::AuditCompare && argv.is_empty())
        || argv.len() > 17
        || argv
            .first()
            .is_some_and(|p| !p.starts_with('/') || p.len() > 255)
        || argv
            .iter()
            .any(|a| a.len() > 256 || a.chars().any(char::is_control))
    {
        return Err(BAD.into());
    }
    Ok(Request { mode, passwd, argv })
}

fn describe(policy: &Policy, argv: &[String]) -> Result<String> {
    if !argv.is_empty() {
        return Ok(format!(
            "{} {}",
            policy.provider,
            audit::verdict(policy, UID, argv)?
        ));
    }
    let permits = policy
        .rules_for_uid(UID)
        .filter(|(permit, _)| *permit)
        .count();
    let denials = policy.rules_for_uid(UID).count() - permits;
    Ok(format!("{} {permits} {denials}", policy.provider))
}

fn evaluate(req: Request, first: &[u8], second: Option<&[u8]>) -> Result<String> {
    if req.mode.has_pair() != second.is_some() {
        return Err(BAD.into());
    }
    let before = proposal::from_entry(first, &req.passwd)?;
    if req.mode == Mode::Audit {
        return Ok(audit::run(&before, UID).unwrap_or_else(|_| "audit-failed".into()));
    }
    let Some(data) = second else {
        return Ok(format!("one {}", describe(&before, &req.argv)?));
    };
    let after = proposal::from_entry(data, &req.passwd)?;
    if matches!(req.mode, Mode::AuditDiff | Mode::AuditCompare) {
        let query = (req.mode == Mode::AuditCompare).then_some(req.argv.as_slice());
        return Ok(
            audit::run_pair(&before, &after, UID, query).unwrap_or_else(|_| "audit-failed".into())
        );
    }
    let old = describe(&before, &req.argv)?;
    let new = describe(&after, &req.argv)?;
    let mut text = format!("two {old} {new}");
    if req.argv.is_empty() {
        // Count exact rule differences, not just differences in table sizes.
        let old: BTreeSet<_> = before.rules_for_uid(UID).collect();
        let new: BTreeSet<_> = after.rules_for_uid(UID).collect();
        for (left, right) in [(&old, &new), (&new, &old)] {
            let permits = left.difference(right).filter(|(permit, _)| *permit).count();
            let denials = left.difference(right).count() - permits;
            text.push_str(&format!(" {permits} {denials}"));
        }
    }
    Ok(text)
}

fn inspect() -> Result<String> {
    let req = request(&read("/project/request", true)?)?;
    let first = read("/project/first.nith", true)?;
    let second = if req.mode.has_pair() {
        Some(read("/project/second.nith", true)?)
    } else {
        if Path::new("/project/second.nith")
            .try_exists()
            .map_err(|_| BAD)?
        {
            return Err(BAD.into());
        }
        None
    };
    evaluate(req, &first, second.as_deref())
}

pub(super) fn run(out: &mut impl Write, uid: u32, gid: u32) -> Result<u8> {
    let text = |p| fs::read_to_string(p).map_err(|_| BAD);
    if (uid, gid) != (UID, UID)
        || text("/proc/1/comm")? != "ninit\n"
        || text("/proc/sys/kernel/osrelease")? != "7.4.0\n"
        || !text("/proc/self/status")?
            .lines()
            .any(|s| s == "NoNewPrivs:\t1")
        || !text("/proc/cmdline")?
            .split_whitespace()
            .any(|s| s == "nixith.review-test=1")
    {
        return Err(BAD.into());
    }
    let result = inspect().unwrap_or_else(|_| "rejected".into());
    writeln!(
        out,
        "NX-REVIEW Linux 7.4.0 ninit uid=1000 gid=1000\nNX-REVIEW {result}"
    )
    .map_err(|_| BAD)?;
    Ok(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    const BASE: &[u8] = include_bytes!("../configs/console/next-personal.nith");
    const OFF: &[u8] = b"system { hostname = \"sample\" init = ninit access = { provider = none } }\ntarget boot {}\n";

    fn query(mode: &str, user: &str, argv: &[&str]) -> Request {
        let mut words = vec!["nith-review-1", mode, user];
        words.extend_from_slice(argv);
        request((words.join("\0") + "\0").as_bytes()).unwrap()
    }

    #[test]
    fn exact_arguments_and_counts_without_values() {
        let one = |args: &[&str]| evaluate(query("review", "demo", args), BASE, None).unwrap();
        assert_eq!(one(&[]), "one doas-rs 2 1");
        assert_eq!(one(&["/bin/id", "-u"]), "one doas-rs authenticate");
        assert_eq!(one(&["/bin/id", "-u", ""]), "one doas-rs arguments");
        assert_eq!(one(&["/bin/sh"]), "one doas-rs explicit");
        assert_eq!(one(&["/bin/other", "private"]), "one doas-rs command");
        assert_eq!(
            evaluate(query("compare", "demo", &[]), BASE, Some(OFF)).unwrap(),
            "two doas-rs 2 1 none 0 0 2 1 0 0"
        );
        let edited = std::str::from_utf8(BASE)
            .unwrap()
            .replace("\"-u\"", "\"-g\"");
        assert_eq!(
            evaluate(query("compare", "demo", &[]), BASE, Some(edited.as_bytes())).unwrap(),
            "two doas-rs 2 1 doas-rs 2 1 1 0 1 0"
        );
        assert_eq!(
            evaluate(
                query("compare", "demo", &["/bin/id", "-u"]),
                BASE,
                Some(OFF)
            )
            .unwrap(),
            "two doas-rs authenticate none disabled"
        );
    }

    #[test]
    fn audit_diff_needs_two_entries_one_uid_and_no_argv() {
        let q = || query("audit-diff", "demo", &[]);
        assert!(request(b"nith-review-1\0audit-diff\0demo\0/bin/id\0").is_err());
        assert!(evaluate(q(), BASE, None).is_err());
        assert!(evaluate(q(), BASE, Some(b"invalid")).is_err());
    }

    #[test]
    fn audit_compare_needs_two_entries_and_an_absolute_request() {
        for input in [
            b"nith-review-1\0audit-compare\0demo\0".as_slice(),
            b"nith-review-1\0audit-compare\0demo\0id\0",
        ] {
            assert!(request(input).is_err());
        }
        let query = || query("audit-compare", "demo", &["/bin/id", ""]);
        assert_eq!(query().argv, ["/bin/id", ""]);
        assert!(evaluate(query(), BASE, None).is_err());
        assert!(evaluate(query(), BASE, Some(b"invalid")).is_err());
    }

    #[test]
    fn validates_both_inputs_and_synthetic_identity() {
        let original = std::str::from_utf8(BASE).unwrap();
        let anna = original.replace("\"demo\"", "\"anna\"");
        assert!(evaluate(query("review", "anna", &[]), BASE, None).is_err());
        assert_eq!(
            evaluate(query("review", "anna", &[]), anna.as_bytes(), None).unwrap(),
            "one doas-rs 2 1"
        );
        assert!(evaluate(query("compare", "demo", &[]), BASE, Some(b"invalid")).is_err());
        assert!(evaluate(query("compare", "demo", &[]), BASE, None).is_err());
        assert!(evaluate(query("review", "demo", &[]), BASE, Some(BASE)).is_err());
        for who in [
            "root", "nobody", "nogroup", "", "abc\n", "a:x", "/a", "UPPER",
        ] {
            assert!(request(format!("nith-review-1\0review\0{who}\0").as_bytes()).is_err());
        }
        for bad in [
            "",
            "nith-review-1\0review\0demo",
            "nith-review-1\0run\0demo\0",
            "nith-review-1\0audit\0demo\0/bin/id\0",
            "nith-review-1\0review\0demo\0id\0",
            "nith-review-1\0review\0demo\0/id\0\n\0",
        ] {
            assert!(request(bad.as_bytes()).is_err());
        }
    }
}
