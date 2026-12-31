use super::{cases, check_changes, compare, Policy};
use std::fmt::Write as _;
use std::path::{Path, PathBuf};

const UID: u32 = 1000;
const PASSWD: &[u8] =
    b"root:x:0:0::/:/bin/false\ndemo:x:1000:1000::/:/bin/false\nanna:x:1001:1001::/:/bin/false\n";
const PATHS: [&str; 2] = ["/bin/a", "/bin/b"];
const VECTORS: [&[&str]; 2] = [&[], &[""]];

fn policy(provider: &str, rows: &[String]) -> Policy {
    let mut rows = rows.to_vec();
    // In the canonical table the subject, target, path and argv are sort keys.
    rows.sort_by(|a, b| {
        a.trim_end_matches('\n')
            .split('\t')
            .skip(2)
            .cmp(b.trim_end_matches('\n').split('\t').skip(2))
    });
    let text = format!(
        "nith-access-1\t{provider}\t{}\n{}",
        rows.len(),
        rows.join("")
    );
    Policy::parse(text.as_bytes(), PASSWD).unwrap()
}

fn row(permit: bool, subject: &str, path: &str, args: &[&str]) -> String {
    let action = if permit { "permit" } else { "deny" };
    let mut row = format!("{action}\t{subject}\troot\t{path}");
    for arg in args {
        write!(row, "\t{arg}").unwrap();
    }
    row.push('\n');
    row
}

fn engine() -> PathBuf {
    PathBuf::from(std::env::var_os("ACCESS_RATTLE").expect("set ACCESS_RATTLE"))
        .canonicalize()
        .unwrap()
}

type Rules = [Option<bool>; 4];

fn outcome(rules: &Rules, path: usize, argv: usize) -> &'static str {
    if rules.iter().all(Option::is_none) {
        return "absent";
    }
    if path == 2 || (rules[2 * path].is_none() && rules[2 * path + 1].is_none()) {
        return "command";
    }
    match (argv < 2).then(|| rules[2 * path + argv]).flatten() {
        Some(true) => "authenticate",
        Some(false) => "explicit",
        None => "arguments",
    }
}

fn expected_details(before: &Rules, after: &Rules) -> (u8, String) {
    // Index two stands for every unlisted value. Only a value with a rule on
    // either side gets a separate index in the joint grid.
    let present: [bool; 4] = std::array::from_fn(|i| before[i].is_some() || after[i].is_some());
    let paths = [present[0] || present[1], present[2] || present[3], true];
    let vectors = [present[0] || present[2], present[1] || present[3], true];
    let mut entries = Vec::new();
    let mut other_denials = 0;
    for (path, _) in paths.iter().enumerate().filter(|(_, included)| **included) {
        for (argv, _) in vectors
            .iter()
            .enumerate()
            .filter(|(_, included)| **included)
        {
            let from = outcome(before, path, argv);
            let to = outcome(after, path, argv);
            if from == to {
                continue;
            }
            if path < 2 && argv < 2 && present[2 * path + argv] {
                let request = [&[PATHS[path]][..], VECTORS[argv]].concat();
                entries.push(format!("{from} -> {to}  {request:?}"));
            } else {
                assert_ne!(from, "authenticate");
                assert_ne!(to, "authenticate");
                other_denials += 1;
            }
        }
    }
    let status = u8::from(!entries.is_empty() || other_denials != 0);
    let mut expected = format!(
        "Changed requests  listed={}  other-denials={other_denials}",
        entries.len()
    );
    for entry in entries {
        write!(expected, "\n{entry}").unwrap();
    }
    (status, expected)
}

#[test]
fn all_small_policy_pairs_match_independent_exact_request_model() {
    // Each of the four requests can have no entry, an explicit deny or a permit.
    let tables: Vec<_> = (0..81)
        .map(|code| {
            let rules: Rules = std::array::from_fn(|i| match code / 3usize.pow(i as u32) % 3 {
                0 => None,
                1 => Some(false),
                _ => Some(true),
            });
            let mut rows = vec![row(true, "1001\tanna", "/bin/a", &["other-user"])];
            for (i, permit) in rules.iter().enumerate() {
                if let Some(permit) = *permit {
                    rows.push(row(permit, "1000\tdemo", PATHS[i / 2], VECTORS[i % 2]));
                }
            }
            let table = policy("doas-rs", &rows);
            let batch = cases(&table, UID).unwrap();
            (rules, table, batch)
        })
        .collect();
    for (before_rules, before, left) in &tables {
        for (after_rules, after, right) in &tables {
            let (expected_status, expected) = expected_details(before_rules, after_rules);
            let (status, report) = compare(before, after, UID, left, right, true).unwrap();
            let (_, details) = report.split_once("\nChanged requests").unwrap();
            assert_eq!(
                (status, format!("Changed requests{details}")),
                (expected_status, expected),
                "{before_rules:?} -> {after_rules:?}"
            );
            assert!(!report.contains("other-user"), "{report}");
        }
    }
}

#[test]
fn reports_exact_requests_and_keeps_each_uids_arguments_separate() {
    let before = policy(
        "doas-rs",
        &[
            row(true, "1000\tdemo", "/bin/id", &["\"quote\"", "кириллица"]),
            row(true, "1000\tdemo", "/bin/nx-review-0", &["nx-review-0"]),
            row(false, "1000\tdemo", "/bin/id", &[]),
            row(true, "1001\tanna", "/bin/id", &["foreign-before"]),
        ],
    );
    let after = policy(
        "doas-rs",
        &[
            row(false, "1000\tdemo", "/bin/id", &["\"quote\"", "кириллица"]),
            row(true, "1000\tdemo", "/bin/id", &[""]),
            row(true, "1001\tanna", "/bin/id", &["foreign-after"]),
        ],
    );
    let engine = engine();
    let (status, report) = check_changes(&before, &after, UID, &engine).unwrap();
    assert_eq!(status, 1);
    assert_eq!(
        report,
        concat!(
            "Simulation only  uid=1000  provider=doas-rs -> doas-rs\n",
            "Rust + Rattle  before=12  after=6  engine-mismatches=0\n",
            "Joint cases=15  paths=3  vectors=5  (including unlisted)\n",
            "authenticate  kept=0  gained=1  lost=2\n",
            "deny  same=7  reason-changed=5\n",
            "policy-changed=true\n",
            "Changed requests  listed=4  other-denials=4\n",
            "explicit -> arguments  [\"/bin/id\"]\n",
            "arguments -> authenticate  [\"/bin/id\", \"\"]\n",
            "authenticate -> explicit  [\"/bin/id\", \"\\\"quote\\\"\", \"кириллица\"]\n",
            "authenticate -> command  [\"/bin/nx-review-0\", \"nx-review-0\"]"
        )
    );
    let (status, report) = check_changes(&before, &after, 1001, &engine).unwrap();
    assert_eq!(status, 1);
    assert_eq!(
        report,
        concat!(
            "Simulation only  uid=1001  provider=doas-rs -> doas-rs\n",
            "Rust + Rattle  before=4  after=4  engine-mismatches=0\n",
            "Joint cases=6  paths=2  vectors=3  (including unlisted)\n",
            "authenticate  kept=0  gained=1  lost=1\n",
            "deny  same=4  reason-changed=0\n",
            "policy-changed=true\n",
            "Changed requests  listed=2  other-denials=0\n",
            "arguments -> authenticate  [\"/bin/id\", \"foreign-after\"]\n",
            "authenticate -> arguments  [\"/bin/id\", \"foreign-before\"]"
        )
    );
}

#[test]
fn disabled_and_provider_only_changes_have_correct_totals() {
    let row = row(true, "1000\tdemo", "/bin/id", &["-u"]);
    let off = policy("none", &[]);
    let doas = policy("doas-rs", std::slice::from_ref(&row));
    let sudo = policy("sudo-rs", &[row]);
    let engine = engine();
    for (before, after, uid, status, expected) in [
        (
            &off,
            &off,
            UID,
            0,
            "Changed requests  listed=0  other-denials=0",
        ),
        (
            &off,
            &doas,
            UID,
            1,
            "Changed requests  listed=1  other-denials=3\n\
             disabled -> authenticate  [\"/bin/id\", \"-u\"]",
        ),
        (
            &doas,
            &off,
            1001,
            1,
            "Changed requests  listed=0  other-denials=1",
        ),
        (
            &doas,
            &sudo,
            UID,
            1,
            "Changed requests  listed=0  other-denials=0",
        ),
    ] {
        let plain = super::check(before, after, uid, &engine).unwrap();
        assert_eq!(plain.0, status);
        assert_eq!(
            check_changes(before, after, uid, &engine).unwrap(),
            (status, format!("{}\n{expected}", plain.1))
        );
    }
    assert_eq!(
        check_changes(&off, &doas, UID, Path::new("/missing-audit-checker")).unwrap_err(),
        super::BAD
    );
}

#[test]
fn two_full_disjoint_tables_list_all_128_rows_in_order() {
    let table = |start| {
        let rows: Vec<_> = (start..start + 64)
            .rev()
            .map(|i| {
                row(
                    true,
                    "1000\tdemo",
                    &format!("/bin/c{i:03}"),
                    &[&format!("arg-{i:03}")],
                )
            })
            .collect();
        policy("doas-rs", &rows)
    };
    let mut expected = String::from(concat!(
        "Simulation only  uid=1000  provider=doas-rs -> doas-rs\n",
        "Rust + Rattle  before=4225  after=4225  engine-mismatches=0\n",
        "Joint cases=16641  paths=129  vectors=129  (including unlisted)\n",
        "authenticate  kept=0  gained=64  lost=64\n",
        "deny  same=129  reason-changed=16384\n",
        "policy-changed=true\n",
        "Changed requests  listed=128  other-denials=16384"
    ));
    for i in 0..128 {
        let transition = if i < 64 {
            "authenticate -> command"
        } else {
            "command -> authenticate"
        };
        write!(
            expected,
            "\n{transition}  [\"/bin/c{i:03}\", \"arg-{i:03}\"]"
        )
        .unwrap();
    }
    assert_eq!(
        check_changes(&table(0), &table(64), UID, &engine()).unwrap(),
        (1, expected)
    );
}
