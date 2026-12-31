//! Read-only comparison after both canonical tables have been validated.
use crate::policy::Policy;
use std::collections::BTreeSet;
use std::fmt::Write;

pub fn render(current: &Policy, proposed: &Policy, uid: u32) -> (u8, String) {
    let rows = |policy: &Policy| -> BTreeSet<(Vec<String>, bool)> {
        policy
            .rules_for_uid(uid)
            .map(|(permit, row)| (row.to_vec(), permit))
            .collect()
    };
    let before = rows(current);
    let after = rows(proposed);
    let provider_changed = current.provider != proposed.provider;
    let mut report = format!("simulation: diff-self uid={uid} (no execution)\n");
    if provider_changed {
        writeln!(
            report,
            "provider: {} -> {}",
            current.provider, proposed.provider
        )
        .unwrap();
    }
    // Row order is lexical (including each separate argv element); removals
    // precede additions. A permit/deny change is one removal and one addition.
    for (mark, from, to) in [("-", &before, &after), ("+", &after, &before)] {
        for (row, permit) in from.difference(to) {
            let action = if *permit { "authenticate" } else { "deny" };
            writeln!(report, "{mark} {action} {} {:?}", row[1], &row[2..]).unwrap();
        }
    }
    (u8::from(provider_changed || before != after), report)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::nith_access;
    const PASSWD: &[u8] = b"root:x:0:0:root:/root:/bin/sh\ndemo:x:1000:1000:Demo:/home/demo:/bin/sh\nalice:x:1001:1001:Alice:/home/alice:/bin/sh\n";
    const SAMPLE: &str = "nith-access-1\tdoas-rs\t3\npermit\t1001\talice\troot\t/bin/id\t-g\ndeny\t1000\tdemo\troot\t/bin/id\npermit\t1000\tdemo\troot\t/bin/id\t-u\n";

    fn parse(text: &str) -> Policy {
        Policy::parse(text.as_bytes(), PASSWD).unwrap()
    }

    #[test]
    fn identity_and_foreign_uid_changes_do_not_leak() {
        let before = parse(SAMPLE);
        let foreign = parse(&SAMPLE.replace("-g", "foreign-secret"));
        for uid in [0, 1000, 1002, u32::MAX] {
            assert_eq!(
                render(&before, &foreign, uid),
                (
                    0,
                    format!("simulation: diff-self uid={uid} (no execution)\n")
                )
            );
        }
        assert_eq!(render(&before, &before, 1001).0, 0);
        assert_eq!(render(&before, &foreign, 1001).0, 1);
    }

    #[test]
    fn argv_boundaries_and_action_changes_are_deterministic() {
        let before = parse(SAMPLE);
        let after = parse(
            &SAMPLE
                .replace("deny\t1000", "permit\t1000")
                .replace("-u", "\t*\ttwo words\t\"quoted\"\tпуть"),
        );
        assert_eq!(render(&before, &after, 1000), (1, concat!(
            "simulation: diff-self uid=1000 (no execution)\n",
            "- deny root [\"/bin/id\"]\n",
            "- authenticate root [\"/bin/id\", \"-u\"]\n",
            "+ authenticate root [\"/bin/id\"]\n",
            "+ authenticate root [\"/bin/id\", \"\", \"*\", \"two words\", \"\\\"quoted\\\"\", \"путь\"]\n"
        ).into()));
    }

    #[test]
    fn provider_change_and_disabled_boundaries() {
        let before = parse(SAMPLE);
        let sudo = parse(&SAMPLE.replace("doas-rs", "sudo-rs"));
        assert_eq!(
            render(&before, &sudo, u32::MAX),
            (
                1,
                format!(
                    "simulation: diff-self uid={} (no execution)\nprovider: doas-rs -> sudo-rs\n",
                    u32::MAX
                )
            )
        );
        let off = parse(nith_access::DISABLED);
        assert_eq!(
            render(&off, &off, 1000),
            (0, "simulation: diff-self uid=1000 (no execution)\n".into())
        );
        assert_eq!(
            render(&before, &off, 1000),
            (
                1,
                concat!(
                    "simulation: diff-self uid=1000 (no execution)\n",
                    "provider: doas-rs -> none\n",
                    "- deny root [\"/bin/id\"]\n",
                    "- authenticate root [\"/bin/id\", \"-u\"]\n"
                )
                .into()
            )
        );
        assert_eq!(
            render(&off, &before, 1001),
            (
                1,
                concat!(
                    "simulation: diff-self uid=1001 (no execution)\n",
                    "provider: none -> doas-rs\n",
                    "+ authenticate root [\"/bin/id\", \"-g\"]\n"
                )
                .into()
            )
        );
    }

    #[test]
    fn proposal_must_be_complete_and_canonical() {
        for length in 0..SAMPLE.len() {
            assert!(Policy::parse(&SAMPLE.as_bytes()[..length], PASSWD).is_err());
        }
        for bad in [
            SAMPLE.replace("1001", "1000"),
            SAMPLE.replace("-g", "a\0b"),
            SAMPLE.to_owned() + "\n",
        ] {
            assert!(Policy::parse(bad.as_bytes(), PASSWD).is_err());
        }
        assert!(Policy::parse(&vec![b'x'; nith_access::LIMIT + 1], PASSWD).is_err());
    }
}
