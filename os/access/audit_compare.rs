//! Compare the two already checked policy grids on a common set of requests.
//! Rattle receives at most 64 labels per axis plus 0 (unlisted) for each side.
//! The union may be larger. Do not truncate it or send out-of-range labels.
use super::{cases, unlisted, verdict, Batch, Policy, Result, BAD};
use std::borrow::Borrow;
use std::collections::BTreeSet;
use std::path::Path;

#[cfg(access_system_audit)]
#[path = "audit_changes.rs"]
mod changes;

#[cfg(all(test, access_system_audit))]
#[path = "audit_changes_tests.rs"]
mod change_tests;

fn joint<T: Clone + Ord>(a: &[T], b: &[T], other: impl Fn(usize) -> T) -> Result<BTreeSet<T>> {
    // A sentinel from the first file could be a real rule in the second.
    let mut keys: BTreeSet<_> = a[1..].iter().chain(&b[1..]).cloned().collect();
    keys.insert(unlisted(&keys, other)?);
    Ok(keys)
}

fn label<T: Borrow<Q>, Q: Ord + ?Sized>(axis: &[T], item: &Q) -> usize {
    axis[1..]
        .binary_search_by(|key| key.borrow().cmp(item))
        .map_or(0, |i| i + 1)
}

fn project(grid: &Batch, policy: &Policy, uid: u32, request: &[String]) -> Result<&'static str> {
    let (path, args) = request.split_first().ok_or(BAD)?;
    let index = label(&grid.paths, path) * grid.vectors.len() + label(&grid.vectors, args);
    let checked = *grid.outcomes.get(index).ok_or(BAD)?;
    // Check the mapping for every joint request against the original matcher.
    if checked != verdict(policy, uid, request)? {
        return Err(BAD.into());
    }
    Ok(checked)
}

fn checked(before: &Policy, after: &Policy, uid: u32, program: &Path) -> Result<(Batch, Batch)> {
    let left = cases(before, uid)?;
    let right = cases(after, uid)?;
    super::transport::exchange_pair(program, [&left, &right]).map_err(|_| BAD)?;
    Ok((left, right))
}

pub(super) fn check(
    before: &Policy,
    after: &Policy,
    uid: u32,
    program: &Path,
) -> Result<(u8, String)> {
    let (left, right) = checked(before, after, uid, program)?;
    compare(before, after, uid, &left, &right, false)
}

#[cfg(access_review_guest)]
pub(super) fn check_request(
    before: &Policy,
    after: &Policy,
    uid: u32,
    program: &Path,
    request: &[String],
) -> Result<String> {
    let (left, right) = checked(before, after, uid, program)?;
    let old = project(&left, before, uid, request)?;
    let new = project(&right, after, uid, request)?;
    Ok(format!(
        "audit-compare {} {old} {} {new}",
        before.provider, after.provider
    ))
}

#[cfg(access_system_audit)]
pub(super) fn check_request(
    before: &Policy,
    after: &Policy,
    uid: u32,
    program: &Path,
    request: &[String],
) -> Result<(u8, String)> {
    // Both complete grids must agree before we disclose either answer.
    // The requested argv stays local, including when a label is unlisted.
    let (left, right) = checked(before, after, uid, program)?;
    let old = project(&left, before, uid, request)?;
    let new = project(&right, after, uid, request)?;
    let changed = before.provider != after.provider || old != new;
    let report = format!(
        "Simulation only  uid={uid}  provider={} -> {}\n\
         Rust + Rattle  before={}  after={}  engine-mismatches=0\n\
         One request  before={old}  after={new}\n\
         request-changed={changed}",
        before.provider,
        after.provider,
        left.outcomes.len(),
        right.outcomes.len()
    );
    Ok((u8::from(changed), report))
}

#[cfg(access_system_audit)]
pub(super) fn check_changes(
    before: &Policy,
    after: &Policy,
    uid: u32,
    program: &Path,
) -> Result<(u8, String)> {
    let (left, right) = checked(before, after, uid, program)?;
    compare(before, after, uid, &left, &right, true)
}

fn compare(
    before: &Policy,
    after: &Policy,
    uid: u32,
    left: &Batch,
    right: &Batch,
    details: bool,
) -> Result<(u8, String)> {
    let paths = joint(&left.paths, &right.paths, |i| format!("/bin/nx-review-{i}"))?;
    let vectors = joint(&left.vectors, &right.vectors, |i| {
        vec![format!("nx-review-{i}")]
    })?;
    let (mut kept, mut gained, mut lost, mut denied, mut changed) = (0, 0, 0, 0, 0);
    for path in &paths {
        for args in &vectors {
            let request: Vec<_> = std::iter::once(path).chain(args).cloned().collect();
            let a = project(left, before, uid, &request)?;
            let b = project(right, after, uid, &request)?;
            match (a, b) {
                ("authenticate", "authenticate") => kept += 1,
                ("authenticate", _) => lost += 1,
                (_, "authenticate") => gained += 1,
                _ if a == b => denied += 1,
                _ => changed += 1,
            }
        }
    }
    let different = before.provider != after.provider || gained + lost + changed != 0;
    #[cfg(access_system_audit)]
    let report = format!(
        "Simulation only  uid={uid}  provider={} -> {}\n\
         Rust + Rattle  before={}  after={}  engine-mismatches=0\n\
         Joint cases={}  paths={}  vectors={}  (including unlisted)\n\
         authenticate  kept={kept}  gained={gained}  lost={lost}\n\
         deny  same={denied}  reason-changed={changed}\n\
         policy-changed={different}",
        before.provider,
        after.provider,
        left.outcomes.len(),
        right.outcomes.len(),
        paths.len() * vectors.len(),
        paths.len(),
        vectors.len()
    );
    #[cfg(access_system_audit)]
    let report = if details {
        let rows = changes::render(before, after, uid, left, right, [gained, lost, changed])?;
        format!("{report}\n{rows}")
    } else {
        report
    };
    #[cfg(access_review_guest)]
    if details {
        return Err(BAD.into());
    }
    // Never send user-entered paths, names or arguments to the host console.
    // Axis counts on the wire exclude the one unlisted representative.
    #[cfg(access_review_guest)]
    let report = format!(
        "audit-diff {} {} {} {} {} {} {} {} {} {} {} {} {kept} {gained} {lost} {denied} {changed}",
        before.provider,
        left.counts[5],
        left.counts[4],
        left.paths.len() - 1,
        left.vectors.len() - 1,
        after.provider,
        right.counts[5],
        right.counts[4],
        right.paths.len() - 1,
        right.vectors.len() - 1,
        paths.len() - 1,
        vectors.len() - 1,
    );
    Ok((u8::from(different), report))
}

#[cfg(all(test, access_system_audit))]
mod tests {
    use super::*;
    use crate::proposal;
    use std::path::PathBuf;

    const PASSWD: &[u8] = b"root:x:0:0::/:/bin/false\ndemo:x:1000:1000::/:/bin/false\nanna:x:1001:1001::/:/bin/false\n";

    fn engine() -> PathBuf {
        PathBuf::from(std::env::var_os("ACCESS_RATTLE").expect("set ACCESS_RATTLE"))
            .canonicalize()
            .unwrap()
    }

    fn from(parts: &str) -> Policy {
        let input = format!(
            r#"system {{ hostname = "audit" init = ninit etc = ["passwd"] access = {{ {parts} }} }}"#
        );
        proposal::from_entry(input.as_bytes(), PASSWD).unwrap()
    }

    fn audited(a: &Policy, b: &Policy, status: u8, lines: &[&str]) {
        let (rc, report) = check(a, b, 1000, &engine()).unwrap();
        assert_eq!(rc, status, "{report}");
        for line in lines {
            assert!(report.contains(line), "no {line:?} in {report}");
        }
        for item in [
            "demo",
            "anna",
            "/bin/",
            "nx-review-",
            "private",
            "two words",
        ] {
            assert!(!report.contains(item), "{report}");
        }
    }

    #[test]
    fn one_request_compares_the_provider_and_only_the_selected_answers() {
        let first = from(
            r#"provider = doas-rs
            permit = [["demo","root","/bin/a","two words",""]]
            deny = [["demo","root","/bin/b"]]"#,
        );
        let other = from(
            r#"provider = doas-rs
            permit = [["demo","root","/bin/a","two words",""]]
            deny = [["demo","root","/bin/b","private"]]"#,
        );
        let switched = from(
            r#"provider = sudo-rs
            permit = [["demo","root","/bin/a","two words",""]]"#,
        );
        let absent = from(r#"provider = doas-rs deny = [["anna","root","/bin/b"]]"#);
        let off = from("provider = none");
        let binary = engine();
        let exact = &["/bin/a", "two words", ""][..];
        for (uid, policy, args, before, after, status) in [
            (1000, &other, exact, "authenticate", "authenticate", 0),
            (1000, &other, &exact[..2], "arguments", "arguments", 0),
            (1000, &switched, exact, "authenticate", "authenticate", 1),
            (1000, &other, &["/bin/b"], "explicit", "arguments", 1),
            (
                1000,
                &other,
                &["/bin/b", "private"],
                "arguments",
                "explicit",
                1,
            ),
            (1000, &absent, &["/bin/other"], "command", "absent", 1),
            (1001, &other, exact, "absent", "absent", 0),
            (1001, &off, exact, "absent", "disabled", 1),
        ] {
            let argv = args.iter().map(|s| s.to_string()).collect::<Vec<_>>();
            let (code, report) = check_request(&first, policy, uid, &binary, &argv).unwrap();
            assert_eq!(code, status, "{report}");
            assert!(report.contains(&format!("One request  before={before}  after={after}")));
            assert!(report.ends_with(&format!("request-changed={}", code == 1)));
            for secret in ["demo", "anna", "/bin/", "two words", "private"] {
                assert!(!report.contains(secret), "{report}");
            }
        }
    }

    #[test]
    fn provider_change_matters_even_if_all_outcomes_match() {
        let old = from(r#"provider = doas-rs permit = [["demo","root","/bin/a"]]"#);
        let new = from(r#"provider = sudo-rs permit = [["demo","root","/bin/a"]]"#);
        audited(
            &old,
            &new,
            1,
            &[
                "provider=doas-rs -> sudo-rs",
                "before=4  after=4  engine-mismatches=0",
                "kept=1  gained=0  lost=0",
                "same=3  reason-changed=0",
                "policy-changed=true",
            ],
        );
    }

    #[test]
    fn equivalent_reordered_policy_ignores_rules_for_other_uids() {
        let old = from(
            r#"provider = doas-rs permit = [
            ["demo","root","/bin/a","two words"],["demo","root","/bin/a","two","words"]]"#,
        );
        let new = from(
            r#"provider = doas-rs permit = [
            ["demo","root","/bin/a","two","words"],["anna","root","/bin/q","private"],
            ["demo","root","/bin/a","two words"]]"#,
        );
        audited(
            &old,
            &new,
            0,
            &[
                "before=6  after=6  engine-mismatches=0",
                "Joint cases=6  paths=2  vectors=3",
                "kept=2  gained=0  lost=0",
                "same=4  reason-changed=0",
                "policy-changed=false",
            ],
        );
        assert_eq!(check(&old, &new, 1001, &engine()).unwrap().0, 1);
    }

    #[test]
    fn explicit_denials_only_can_change_the_reasons() {
        let old = from(r#"provider = doas-rs deny = [["demo","root","/bin/id"]]"#);
        let new = from(r#"provider = doas-rs deny = [["demo","root","/bin/id",""]]"#);
        audited(
            &old,
            &new,
            1,
            &[
                "Joint cases=6  paths=2  vectors=3",
                "kept=0  gained=0  lost=0",
                "same=4  reason-changed=2",
            ],
        );
    }

    #[test]
    fn absent_and_disabled_have_one_representative_and_different_reasons() {
        let absent = from(r#"provider = doas-rs permit = [["anna","root","/bin/q","private"]]"#);
        let none = from("provider = none");
        audited(
            &absent,
            &none,
            1,
            &["Joint cases=1 ", "same=0  reason-changed=1"],
        );
        audited(
            &none,
            &none,
            0,
            &["Joint cases=1 ", "same=1  reason-changed=0"],
        );
    }

    #[test]
    fn one_sides_sentinel_can_be_a_real_rule_on_the_other() {
        let old = from(
            r#"provider = doas-rs permit = [
            ["demo","root","/bin/nx-review-0","nx-review-0"],["demo","root","/bin/a"]]"#,
        );
        let new = from(
            r#"provider = doas-rs permit = [
            ["demo","root","/bin/nx-review-1","nx-review-1"],["demo","root","/bin/a"],
            ["demo","root","/bin/a",""]]"#,
        );
        audited(
            &old,
            &new,
            1,
            &[
                "before=9  after=12",
                "Joint cases=20  paths=4  vectors=5",
                "kept=1  gained=2  lost=1",
                "same=8  reason-changed=8",
            ],
        );
        audited(&new, &old, 1, &["kept=1  gained=1  lost=2"]);
    }

    #[test]
    fn full_disjoint_grids_do_not_overflow_the_rattle_label_space() {
        let table = |offset| {
            let rows = (offset..offset + 64)
                .map(|i| format!(r#"["demo","root","/bin/id{i}","private{i}"]"#))
                .collect::<Vec<_>>()
                .join(",");
            from(&format!("provider = doas-rs permit = [{rows}]"))
        };
        audited(
            &table(0),
            &table(64),
            1,
            &[
                "before=4225  after=4225  engine-mismatches=0",
                "Joint cases=16641  paths=129  vectors=129",
                "kept=0  gained=64  lost=64",
                "same=129  reason-changed=16384",
            ],
        );
    }

    #[test]
    fn no_partial_report_on_checker_or_projection_failure() {
        let a = from("provider = none");
        let b = from(r#"provider = doas-rs permit = [["demo","root","/bin/q","private"]]"#);
        assert_eq!(
            check(&a, &b, 1000, Path::new("/missing-audit-checker")).unwrap_err(),
            BAD
        );
        let mut bad = cases(&b, 1000).unwrap();
        bad.outcomes[0] = "authenticate";
        assert_eq!(
            compare(&a, &b, 1000, &cases(&a, 1000).unwrap(), &bad, false).unwrap_err(),
            BAD
        );
    }

    #[test]
    fn comparison_modes_require_an_explicit_flag_for_one_request() {
        use super::super::installed::{comparison, View};
        for args in [
            "--changes",
            "--changes foo",
            "--request",
            "--request --compare a",
            "--request --between-nith a b",
            "--request --compare --nith a --",
            "--request --compare a /bin/id",
            "--request --compare a -- id -u",
            "--request --between-nith a b -- ./id",
            "--request --compare --between-nith a b -- /bin/id",
            "--request --changes --compare a -- /bin/id",
            "--changes --request --compare a -- /bin/id",
            "--request --request --compare a -- /bin/id",
            "--request --nith a -- /bin/id",
            "--request a -- /bin/id",
            "--changes --nith a",
            "--changes --changes --compare a",
            "--changes --compare --between-nith a b",
            "--compare --changes --nith a",
            "--changes --between-nith a b -- /bin/id",
            "--between-nith a b --changes",
            "--compare",
            "--compare --nith",
            "--compare --nith a -- /bin/id",
            "--compare --between-nith a b",
            "--compare a b",
            "--compare -a",
            "--between-nith",
            "--between-nith a",
            "--between-nith a b -- /bin/id",
            "--between-nith a b c",
            "--between-nith --nith a",
        ] {
            let words: Vec<_> = args.split_whitespace().map(str::to_owned).collect();
            assert!(comparison(&words).is_err(), "{args}");
        }
        for args in ["--compare a", "--compare --nith a", "--between-nith a b"] {
            let words: Vec<_> = args.split_whitespace().map(str::to_owned).collect();
            assert!(
                matches!(comparison(&words).unwrap().unwrap().1, View::Summary),
                "{args}"
            );
            let mut detailed = vec!["--changes".to_owned()];
            detailed.extend_from_slice(&words);
            assert!(
                matches!(comparison(&detailed).unwrap().unwrap().1, View::Changes),
                "{args}"
            );
            let mut query = vec!["--request".to_owned()];
            query.extend(words);
            let argv = ["/bin/a", "two words", "", "--", "--changes"];
            query.push("--".into());
            query.extend(argv.map(str::to_owned));
            let (pair, view) = comparison(&query).unwrap().unwrap();
            let View::Request(request) = view else {
                panic!("{args}")
            };
            assert_eq!(request, argv);
            assert_eq!(pair.request, Some(request));
        }
        for args in ["", "a", "--nith a"] {
            let words: Vec<_> = args.split_whitespace().map(str::to_owned).collect();
            assert!(comparison(&words).unwrap().is_none(), "{args}");
        }
    }
}
