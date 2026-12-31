//! Guest-only differential check of a policy restricted to a single UID.
//! Rust uses the ordinary exact matcher. The Rattle process sees only opaque
//! command and argument-vector numbers, and scans one rule at a time.
use super::{Policy, Verdict};
use std::collections::BTreeSet;
use std::fmt::Write as _;
use std::io;
use std::path::Path;

#[path = "audit_transport.rs"]
mod transport;

#[path = "audit_compare.rs"]
mod compare;

#[cfg(access_system_audit)]
#[path = "audit_self.rs"]
pub(super) mod installed;

const BAD: &str = "access audit failed";
type Result<T> = std::result::Result<T, String>;

pub(super) fn verdict(policy: &Policy, uid: u32, argv: &[String]) -> Result<&'static str> {
    let answer = policy.explain_uid(uid, argv);
    match (answer.verdict, answer.reason) {
        (Verdict::Authenticate, "exact rule, authentication required") => Ok("authenticate"),
        (Verdict::Deny, "explicit deny") => Ok("explicit"),
        (Verdict::Deny, "arguments differ") => Ok("arguments"),
        (Verdict::Deny, "command not listed for subject") => Ok("command"),
        (Verdict::Deny, "no rule for current uid") => Ok("absent"),
        (Verdict::Deny, "provider disabled") => Ok("disabled"),
        _ => Err(BAD.into()),
    }
}

type Counts = [usize; 6];
const REASONS: [&str; 6] = [
    "disabled",
    "absent",
    "command",
    "arguments",
    "explicit",
    "authenticate",
];

struct Batch {
    input: String,
    expected: String,
    counts: Counts,
    // Element zero is the unlisted representative, followed by sorted labels.
    paths: Vec<String>,
    vectors: Vec<Vec<String>>,
    outcomes: Vec<&'static str>,
}

// Zero represents every unlisted command or unlisted argument vector.
// A missing vector is different from the empty vector, which can be a rule.
fn unlisted<T: Ord>(known: &BTreeSet<T>, sample: impl Fn(usize) -> T) -> Result<T> {
    (0..=known.len())
        .map(sample)
        .find(|v| !known.contains(v))
        .ok_or_else(|| BAD.into())
}

fn cases(policy: &Policy, uid: u32) -> Result<Batch> {
    let rules: Vec<_> = policy.rules_for_uid(uid).collect();
    if rules.len() > 64 {
        return Err(BAD.into());
    }
    let paths: BTreeSet<_> = rules.iter().map(|(_, row)| row[2].clone()).collect();
    let vectors: BTreeSet<_> = rules.iter().map(|(_, row)| row[3..].to_vec()).collect();
    let other_path = unlisted(&paths, |i| format!("/bin/nx-review-{i}"))?;
    let other_vector = unlisted(&vectors, |i| vec![format!("nx-review-{i}")])?;
    let mut batch = Batch {
        input: String::new(),
        expected: String::new(),
        counts: [0; 6],
        paths: std::iter::once(other_path).chain(paths).collect(),
        vectors: std::iter::once(other_vector).chain(vectors).collect(),
        outcomes: Vec::new(),
    };
    let (paths, vectors) = (&batch.paths, &batch.vectors);
    let mut rows = String::new();
    for (allow, row) in rules {
        let c = paths.iter().position(|v| v == &row[2]).ok_or(BAD)?;
        let a = vectors
            .iter()
            .position(|v| v.as_slice() == &row[3..])
            .ok_or(BAD)?;
        write!(rows, " {} {c} {a}", u8::from(allow)).map_err(|_| BAD)?;
    }
    let enabled = u8::from(policy.provider != "none");
    for (c, command) in paths.iter().enumerate() {
        for (a, args) in vectors.iter().enumerate() {
            let query: Vec<_> = std::iter::once(command).chain(args).cloned().collect();
            let reason = verdict(policy, uid, &query)?;
            let index = REASONS.iter().position(|&s| s == reason).ok_or(BAD)?;
            batch.counts[index] += 1;
            batch.outcomes.push(reason);
            writeln!(batch.input, "review {enabled} {c} {a}{rows}").map_err(|_| BAD)?;
            writeln!(batch.expected, "{}", 10 + index).map_err(|_| BAD)?;
        }
    }
    Ok(batch)
}

fn cross_check(batch: &Batch, program: &Path) -> io::Result<()> {
    transport::exchange(program, batch.input.as_bytes(), batch.expected.as_bytes())
}

#[cfg(access_review_guest)]
pub(super) fn run_pair(
    before: &Policy,
    after: &Policy,
    uid: u32,
    query: Option<&[String]>,
) -> Result<String> {
    if [before, after]
        .iter()
        .any(|p| p.rules_for_uid(uid).count() != p.len())
    {
        return Err(BAD.into());
    }
    let program = Path::new("/bin/access-rattle");
    match query {
        Some(query) => compare::check_request(before, after, uid, program, query),
        None => compare::check(before, after, uid, program).map(|(_, summary)| summary),
    }
}

#[cfg(access_review_guest)]
pub(super) fn run(policy: &Policy, uid: u32) -> Result<String> {
    if policy.rules_for_uid(uid).count() != policy.len() {
        return Err(BAD.into());
    }
    let batch = cases(policy, uid)?;
    // Fixed, checked binary from the sealed image. No user arguments,
    // shell, environment variables, PATH lookup or fallback implementation.
    cross_check(&batch, Path::new("/bin/access-rattle")).map_err(|_| BAD)?;
    let [disabled, absent, command, arguments, explicit, authenticate] = batch.counts;
    Ok(format!(
        "audit {} {} {} {disabled} {absent} {command} {arguments} {explicit} {authenticate}",
        policy.provider,
        batch.paths.len() - 1,
        batch.vectors.len() - 1
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::proposal;
    const PASSWD: &[u8] = b"root:x:0:0::/:/bin/false\ndemo:x:1000:1000::/:/bin/false\n";

    fn check(data: &[u8], counts: Counts) -> Batch {
        let policy = proposal::from_entry(data, PASSWD).unwrap();
        let batch = cases(&policy, 1000).unwrap();
        assert_eq!(batch.counts, counts);
        assert!(batch.input.lines().all(|l| l
            .strip_prefix("review ")
            .unwrap()
            .bytes()
            .all(|b| b.is_ascii_digit() || b == b' ')));
        let oracle = std::env::var_os("ACCESS_RATTLE").expect("set ACCESS_RATTLE");
        cross_check(&batch, &Path::new(&oracle).canonicalize().unwrap()).unwrap();
        batch
    }

    #[test]
    fn cross_product_does_not_mix_programs_and_argument_vectors() {
        let sample = include_bytes!("../configs/console/next-personal.nith");
        let batch = check(sample, [0, 0, 4, 9, 1, 2]);
        assert_eq!(batch.expected.len(), 48);
        assert!(cross_check(&batch, Path::new("/missing-oracle-nixith-review")).is_err());
        let mut wrong = batch;
        wrong.expected.replace_range(..2, "15");
        let oracle = std::env::var_os("ACCESS_RATTLE").unwrap();
        assert!(cross_check(&wrong, &Path::new(&oracle).canonicalize().unwrap()).is_err());
    }

    #[test]
    fn both_exchanges_must_succeed_before_reporting_a_difference() {
        let data = include_bytes!("../configs/console/next-personal.nith");
        let policy = proposal::from_entry(data, PASSWD).unwrap();
        let correct = cases(&policy, 1000).unwrap();
        let mut wrong = cases(&policy, 1000).unwrap();
        wrong.expected.clear();
        let oracle = std::env::var_os("ACCESS_RATTLE").expect("set ACCESS_RATTLE");
        let program = Path::new(&oracle).canonicalize().unwrap();
        for pair in [[&wrong, &correct], [&correct, &wrong]] {
            let error = transport::exchange_pair(&program, pair).unwrap_err();
            assert_eq!(error.kind(), io::ErrorKind::InvalidData);
        }
        transport::exchange_pair(&program, [&correct, &correct]).unwrap();
    }

    #[test]
    fn shared_empty_quoted_and_unlisted_vectors_are_distinct() {
        check(
            br#"system { hostname = "audit" init = ninit access = { provider = none } }"#,
            [1, 0, 0, 0, 0, 0],
        );
        let input = br#"system {
            hostname = "audit" init = ninit etc = ["passwd"]
            access = {
                provider = sudo-rs
                permit = [["demo","root","/bin/id"], ["demo","root","/bin/id",""],
                          ["demo","root","/bin/nx-review-0","nx-review-0"],
                          ["demo","root","/bin/id","two words"]]
                deny = [["demo","root","/bin/nx-review-0",""]]
            }
        }"#;
        let batch = check(input, [0, 0, 5, 5, 1, 4]);
        assert_eq!((batch.paths.len(), batch.vectors.len()), (3, 5));
    }

    #[cfg(access_review_guest)]
    #[test]
    fn audit_diff_wire_uses_exact_counts_without_any_policy_text() {
        const BASE: &[u8] = include_bytes!("../configs/console/next-personal.nith");
        const OFF: &[u8] =
            br#"system { hostname = "sample" init = ninit access = { provider = none } }"#;
        let oracle = std::env::var_os("ACCESS_RATTLE").expect("set ACCESS_RATTLE");
        let binary = Path::new(&oracle).canonicalize().unwrap();
        let verify = |first: &[u8], second: &[u8]| {
            let uid = 1000;
            let one = proposal::from_entry(first, PASSWD).unwrap();
            let two = proposal::from_entry(second, PASSWD).unwrap();
            super::compare::check(&one, &two, uid, &binary).unwrap()
        };
        assert_eq!(
            verify(BASE, BASE),
            (
                0,
                "audit-diff doas-rs 2 1 3 3 doas-rs 2 1 3 3 3 3 2 0 0 14 0".into()
            )
        );
        assert_eq!(
            verify(BASE, OFF),
            (
                1,
                "audit-diff doas-rs 2 1 3 3 none 0 0 0 0 3 3 0 0 2 0 14".into()
            )
        );
        assert_eq!(
            verify(OFF, OFF),
            (
                0,
                "audit-diff none 0 0 0 0 none 0 0 0 0 0 0 0 0 0 1 0".into()
            )
        );
        let edited = std::str::from_utf8(BASE)
            .unwrap()
            .replace("\"-u\"", "\"-g\"");
        assert_eq!(
            verify(BASE, edited.as_bytes()),
            (
                1,
                "audit-diff doas-rs 2 1 3 3 doas-rs 2 1 3 3 3 4 1 1 1 17 0".into()
            )
        );
    }

    #[cfg(access_review_guest)]
    #[test]
    fn audit_compare_wire_uses_exact_verdicts_without_any_policy_text() {
        let policy = |provider, rules| {
            let input = format!(
                r#"system {{
                    hostname = "audit" init = ninit etc = ["passwd"]
                    access = {{ provider = {provider} {rules} }}
                }}"#
            );
            proposal::from_entry(input.as_bytes(), PASSWD).unwrap()
        };
        let before = policy(
            "doas-rs",
            r#"permit = [["demo", "root", "/bin/private", ""]] "#,
        );
        let after = policy(
            "sudo-rs",
            r#"permit = [["demo", "root", "/bin/private"]]
               deny = [["demo", "root", "/bin/private", ""]]"#,
        );
        let off = policy("none", "");
        let oracle = std::env::var_os("ACCESS_RATTLE").expect("set ACCESS_RATTLE");
        let binary = Path::new(&oracle).canonicalize().unwrap();
        for (request, to, expected) in [
            (
                &["/bin/private", ""][..],
                &after,
                "audit-compare doas-rs authenticate sudo-rs explicit",
            ),
            (
                &["/bin/private"][..],
                &after,
                "audit-compare doas-rs arguments sudo-rs authenticate",
            ),
            (
                &["/bin/other", "private argument"][..],
                &off,
                "audit-compare doas-rs command none disabled",
            ),
        ] {
            let argv: Vec<_> = request.iter().map(|arg| (*arg).to_owned()).collect();
            assert_eq!(
                compare::check_request(&before, to, 1000, &binary, &argv).unwrap(),
                expected
            );
        }
    }

    #[test]
    fn maximal_table_drains_both_pipes() {
        let rows = (0..64)
            .map(|i| format!(r#"["demo","root","/bin/id{i}","private{i}"]"#))
            .collect::<Vec<_>>()
            .join(",");
        let input = format!(
            r#"system {{ hostname = "audit" init = ninit etc=["passwd"]
                          access = {{ provider = doas-rs permit = [{rows}] }} }}"#
        );
        let batch = check(input.as_bytes(), [0, 0, 65, 4096, 0, 64]);
        assert_eq!(batch.expected.len(), 4225 * 3);
        assert!(!batch.input.contains("private"));
    }
}
