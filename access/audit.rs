//! Guest-only differential check of a policy restricted to a single UID.
//! Rust uses the ordinary exact matcher. The Rattle process sees only opaque
//! command and argument-vector numbers, and scans one rule at a time.
use super::{Policy, Verdict};
use std::collections::BTreeSet;
use std::fmt::Write as _;
use std::io::{self, Read, Write};
use std::path::Path;
use std::process::{Command, Stdio};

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
    paths: usize,
    vectors: usize,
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
        paths: paths.len(),
        vectors: vectors.len(),
    };
    let paths: Vec<_> = std::iter::once(other_path).chain(paths).collect();
    let vectors: Vec<_> = std::iter::once(other_vector).chain(vectors).collect();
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
            writeln!(batch.input, "review {enabled} {c} {a}{rows}").map_err(|_| BAD)?;
            writeln!(batch.expected, "{}", 10 + index).map_err(|_| BAD)?;
        }
    }
    Ok(batch)
}

fn cross_check(batch: &Batch, program: &Path) -> io::Result<()> {
    // At 64 paths and 64 distinct argument vectors both pipes can fill.
    // Read replies concurrently, cap the response and reject partial output.
    let mut child = Command::new(program)
        .env_clear()
        .current_dir("/")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    let mut sink = child.stdin.take().ok_or_else(|| io::Error::other(BAD))?;
    let replies = child.stdout.take().ok_or_else(|| io::Error::other(BAD))?;
    let answer = std::thread::scope(|scope| -> io::Result<Vec<u8>> {
        let writing = std::thread::Builder::new()
            .spawn_scoped(scope, move || sink.write_all(batch.input.as_bytes()))?;
        let mut data = Vec::new();
        replies
            .take(batch.expected.len() as u64 + 1)
            .read_to_end(&mut data)?;
        writing.join().map_err(|_| io::Error::other(BAD))??;
        Ok(data)
    });
    let status = child.wait()?;
    if !status.success() || answer? != batch.expected.as_bytes() {
        return Err(io::Error::other(BAD));
    }
    Ok(())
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
        policy.provider, batch.paths, batch.vectors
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
        assert_eq!((batch.paths, batch.vectors), (2, 4));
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
