//! Match an immutable proposal against one exact request. No system calls.
use crate::nith_access::{accounts, Access, LIMIT, MAX_RULES};
use std::collections::BTreeMap;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
#[repr(u8)]
pub enum Verdict {
    Deny = 0,
    Authenticate = 1,
    Allow = 2,
}

/// The order is part of the numeric protocol with the independent Rattle implementation.
pub fn decide(bits: [bool; 8]) -> Verdict {
    let result = rust_decide(bits);
    #[cfg(access_paired)]
    let result = crate::paired::vote(bits, result);
    result
}

pub(crate) fn rust_decide(bits: [bool; 8]) -> Verdict {
    let [enabled, subject, target, command, arguments, permit, blocked, authenticated] = bits;
    if !(enabled && subject && target && command && arguments && permit) || blocked {
        Verdict::Deny
    } else if authenticated {
        Verdict::Allow
    } else {
        Verdict::Authenticate
    }
}

/// The in-memory console verifier cannot turn a pending or failed request
/// into a success. Missing records compare equal as Options, so presence
/// and equality are distinct facts.
#[cfg(any(test, all(access_console_lab, access_pam_lab)))]
pub fn confirm(verdict: Verdict, current: [bool; 4]) -> Verdict {
    let result = rust_confirm(verdict, current);
    #[cfg(access_paired)]
    let result = crate::paired::confirm(verdict == Verdict::Allow, current, result);
    result
}

#[cfg(any(test, all(access_console_lab, access_pam_lab)))]
pub(crate) fn rust_confirm(verdict: Verdict, current: [bool; 4]) -> Verdict {
    if verdict == Verdict::Allow && current.iter().all(|fact| *fact) {
        Verdict::Allow
    } else {
        Verdict::Deny
    }
}

pub struct Policy {
    pub provider: String,
    subjects: BTreeMap<String, u32>,
    rules: BTreeMap<Vec<String>, bool>,
}

pub struct Explanation {
    pub verdict: Verdict,
    pub reason: &'static str,
}

impl Policy {
    pub fn parse(raw: &[u8], passwd: &[u8]) -> Result<Self, String> {
        if raw.len() > LIMIT || passwd.len() > LIMIT {
            return Err("oversized input".into());
        }
        let text = std::str::from_utf8(raw).map_err(|_| "invalid policy encoding")?;
        let mut lines = text.split_terminator('\n');
        let mut header = lines.next().ok_or("missing policy")?.split('\t');
        if header.next() != Some("nith-access-1") {
            return Err("unknown policy version".into());
        }
        let provider = header.next().ok_or("no provider")?.to_owned();
        let count = header
            .next()
            .and_then(|s| s.parse::<usize>().ok())
            .ok_or("no rule count")?;
        if count > MAX_RULES || header.next().is_some() {
            return Err("invalid policy header".into());
        }
        let known = if provider == "none" {
            BTreeMap::new()
        } else {
            accounts(passwd)?
        };
        let mut entries = Vec::new();
        for line in lines {
            if entries.len() == count {
                return Err("trailing data".into());
            }
            let mut fields = line.splitn(22, '\t');
            let permit = match fields.next() {
                Some("permit") => true,
                Some("deny") => false,
                _ => return Err("unknown rule".into()),
            };
            let uid = fields
                .next()
                .and_then(|s| s.parse::<u32>().ok())
                .ok_or("no subject uid")?;
            let rule = fields.map(str::to_owned).collect::<Vec<_>>();
            let name = rule.first().ok_or("missing subject")?;
            if known.get(name.as_str()) != Some(&uid) {
                return Err("subject and uid do not match the account database".into());
            }
            entries.push((permit, rule));
        }
        if entries.len() != count {
            return Err("truncated policy".into());
        }
        // Re-run the Nith schema and require its byte-for-byte canonical representation.
        let schema = Access::new(provider.clone(), entries.clone())?;
        let etc = BTreeMap::from([("passwd".to_owned(), passwd.to_vec())]);
        if schema.compile(&etc)? != raw {
            return Err("noncanonical policy".into());
        }
        let rules = entries
            .into_iter()
            .map(|(permit, row)| (row, permit))
            .collect();
        Ok(Self {
            provider,
            subjects: known
                .into_iter()
                .map(|(name, uid)| (name.to_owned(), uid))
                .collect(),
            rules,
        })
    }

    pub fn len(&self) -> usize {
        self.rules.len()
    }

    // The account validator rejects ambiguous names and numeric IDs.
    // Reuse the same lookup for the listing, simulation and PAM test.
    pub fn rules_for_uid(&self, uid: u32) -> impl Iterator<Item = (bool, &[String])> {
        self.rules.iter().filter_map(move |(row, &permit)| {
            (self.subjects.get(&row[0]) == Some(&uid)).then_some((permit, row.as_slice()))
        })
    }

    fn request_uid(&self, uid: u32, command: &[String]) -> Option<Vec<String>> {
        let (_, rule) = self.rules_for_uid(uid).next()?;
        let mut query = vec![rule[0].clone(), "root".to_owned()];
        query.extend_from_slice(command);
        Some(query)
    }

    pub fn explain_uid(&self, uid: u32, command: &[String]) -> Explanation {
        match self.request_uid(uid, command) {
            Some(query) => self.explain(&query),
            None => Explanation {
                verdict: Verdict::Deny,
                reason: if self.provider == "none" {
                    "provider disabled"
                } else {
                    "no rule for current uid"
                },
            },
        }
    }

    // Only the in-memory PAM test has a verifier. Its callback receives the
    // account resolved by the policy, never a name from the requesting peer.
    #[cfg(any(test, access_pam_lab))]
    pub fn authenticate_uid(
        &self,
        uid: u32,
        command: &[String],
        verify: impl FnOnce(&str) -> bool,
    ) -> Verdict {
        let Some(query) = self.request_uid(uid, command) else {
            return Verdict::Deny;
        };
        if self.provider != "doas-rs"
            || self.explain(&query).verdict != Verdict::Authenticate
            || !verify(&query[0])
        {
            return Verdict::Deny;
        }
        self.evaluate(&query, true).verdict
    }

    pub fn explain(&self, request: &[String]) -> Explanation {
        self.evaluate(request, false)
    }

    fn evaluate(&self, request: &[String], authenticated: bool) -> Explanation {
        let [user, target, command, ..] = request else {
            return Explanation {
                verdict: Verdict::Deny,
                reason: "incomplete request",
            };
        };
        let enabled = self.provider != "none";
        let subject = self.subjects.contains_key(user);
        let as_root = target == "root";
        let path = self
            .rules
            .keys()
            .any(|r| r[0] == *user && r[1] == *target && r[2] == *command);
        // Never combine a matching prefix with an argument vector from another row.
        let matched = self.rules.get(request);
        let facts = [
            enabled,
            subject,
            as_root,
            path,
            matched.is_some(),
            matched == Some(&true),
            matched == Some(&false),
            authenticated,
        ];
        let reason = match facts {
            [false, ..] => "provider disabled",
            [_, false, ..] => "unknown subject",
            [_, _, false, ..] => "unknown target",
            [_, _, _, false, ..] if !self.rules.keys().any(|r| r[0] == *user) => {
                "no rules for subject"
            }
            [_, _, _, false, ..] => "command not listed for subject",
            [_, _, _, _, false, ..] => "arguments differ",
            [_, _, _, _, _, _, true, _] => "explicit deny",
            [_, _, _, _, _, _, _, true] => "authenticated exact rule",
            _ => "exact rule, authentication required",
        };
        Explanation {
            verdict: decide(facts),
            reason,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::nith_access;
    use std::io::Write;
    use std::process::{Command, Stdio};

    const PASSWD: &[u8] = b"root:x:0:0:root:/root:/bin/sh\ndemo:x:1000:1000:Demo:/home/demo:/bin/sh\nalice:x:1001:1001:Alice:/home/alice:/bin/sh\n";
    const SAMPLE: &str = "nith-access-1\tdoas-rs\t3\npermit\t1001\talice\troot\t/bin/id\t-g\ndeny\t1000\tdemo\troot\t/bin/id\npermit\t1000\tdemo\troot\t/bin/id\t-u\n";

    fn request(words: &[&str]) -> Vec<String> {
        words.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn list_only_the_current_accounts_rows_including_denials() {
        let policy = Policy::parse(SAMPLE.as_bytes(), PASSWD).unwrap();
        let rows: Vec<_> = policy.rules_for_uid(1000).collect();
        assert_eq!(rows.len(), 2);
        assert_eq!(
            rows[0],
            (false, request(&["demo", "root", "/bin/id"]).as_slice())
        );
        assert_eq!(
            rows[1],
            (true, request(&["demo", "root", "/bin/id", "-u"]).as_slice())
        );
        assert_eq!(policy.rules_for_uid(1001).count(), 1);
        assert_eq!(policy.rules_for_uid(1002).count(), 0);
        let off = Policy::parse(nith_access::DISABLED.as_bytes(), b"").unwrap();
        assert_eq!(off.rules_for_uid(1000).count(), 0);
    }

    #[test]
    fn verify_only_after_matching_uid_provider_and_exact_action() {
        let policy = Policy::parse(SAMPLE.as_bytes(), PASSWD).unwrap();
        let correct = request(&["/bin/id", "-u"]);
        let refuse_prompt: fn(&str) -> bool =
            |_| panic!("authentication requested for a denied action");
        for (uid, words) in [
            (0, &["/bin/id", "-u"][..]),
            (1001, &["/bin/id", "-u"][..]),
            (1000, &["/bin/id"][..]),
            (1000, &["/bin/id", "-u", ""][..]),
            (1000, &["/bin/other", "-u"][..]),
            (1000, &[][..]),
        ] {
            assert_eq!(
                policy.authenticate_uid(uid, &request(words), refuse_prompt),
                Verdict::Deny
            );
        }
        let other = SAMPLE.replace("doas-rs", "sudo-rs");
        let sudo = Policy::parse(other.as_bytes(), PASSWD).unwrap();
        assert_eq!(
            sudo.authenticate_uid(1000, &correct, refuse_prompt),
            Verdict::Deny
        );
        let off = Policy::parse(nith_access::DISABLED.as_bytes(), b"").unwrap();
        assert_eq!(
            off.authenticate_uid(1000, &correct, refuse_prompt),
            Verdict::Deny
        );
        for accepted in [false, true, false] {
            let mut count = 0;
            let decision = policy.authenticate_uid(1000, &correct, |name| {
                assert_eq!(name, "demo");
                count += 1;
                accepted
            });
            assert_eq!(count, 1);
            assert_eq!(
                decision,
                if accepted {
                    Verdict::Allow
                } else {
                    Verdict::Deny
                }
            );
        }
    }

    #[test]
    fn exact_match_for_a_single_row() {
        let policy = Policy::parse(SAMPLE.as_bytes(), PASSWD).unwrap();
        let verdict = |words: &[&str]| policy.explain(&request(words)).verdict;
        assert_eq!(
            verdict(&["demo", "root", "/bin/id", "-u"]),
            Verdict::Authenticate
        );
        assert_eq!(
            verdict(&["alice", "root", "/bin/id", "-g"]),
            Verdict::Authenticate
        );
        for words in [
            &["demo", "root", "/bin/id"][..],
            &["demo", "root", "/bin/id", "-g"],
            &["demo", "alice", "/bin/id", "-u"],
            &["demo", "root", "/bin/id", "-u", ""],
            &["alice", "root", "/bin/id", "-u"],
            &["1000", "root", "/bin/id", "-u"],
            &["demo", "root", "id", "-u"],
            &["demo", "root", "/bin/./id", "-u"],
            &["demo", "root", "/bin/id", "-u "],
            &["demo", "root", "/bin/id", "--help"],
            &[],
        ] {
            assert_eq!(verdict(words), Verdict::Deny);
        }
    }

    #[test]
    fn caller_uses_the_bound_uid_and_fixed_target() {
        let policy = Policy::parse(SAMPLE.as_bytes(), PASSWD).unwrap();
        let id_u = request(&["/bin/id", "-u"]);
        assert_eq!(
            policy.explain_uid(1000, &id_u).verdict,
            Verdict::Authenticate
        );
        for uid in [0, 1001, 2000, u32::MAX] {
            assert_eq!(policy.explain_uid(uid, &id_u).verdict, Verdict::Deny);
        }
        let id_g = request(&["/bin/id", "-g"]);
        assert_eq!(
            policy.explain_uid(1001, &id_g).verdict,
            Verdict::Authenticate
        );
        assert_eq!(policy.explain_uid(1000, &id_g).verdict, Verdict::Deny);
        let off = Policy::parse(nith_access::DISABLED.as_bytes(), b"").unwrap();
        assert_eq!(off.explain_uid(1000, &id_u).reason, "provider disabled");
    }

    #[test]
    fn reject_invalid_policy_as_a_whole() {
        for bad in [
            SAMPLE.trim_end().into(),
            SAMPLE.replacen("\t3\n", "\t4\n", 1),
            SAMPLE.replace("1001", "1000"),
            SAMPLE.replace("1000", "01000"),
            SAMPLE.replace("alice", "demo"),
            SAMPLE.replace("doas-rs", "other"),
            SAMPLE.replace("permit", "allow"),
            SAMPLE.replace("deny", "permit\r"),
            SAMPLE.replace("/bin/id", "/tmp/bad"),
            SAMPLE.replace("-u", "a\0b"),
            SAMPLE.replace("-u", &"b".repeat(257)),
            SAMPLE.to_owned() + "\n",
            SAMPLE.replace("3\n", "4\n") + "deny\t1000\tdemo\troot\t/bin/id\t-u\n",
        ] {
            assert!(Policy::parse(bad.as_bytes(), PASSWD).is_err());
        }
        for i in 0..SAMPLE.len() {
            assert!(Policy::parse(&SAMPLE.as_bytes()[..i], PASSWD).is_err());
        }
        assert!(Policy::parse(SAMPLE.as_bytes(), b"").is_err());
        assert!(Policy::parse(&vec![b'a'; LIMIT + 1], PASSWD).is_err());
    }

    #[test]
    fn default_off_and_no_implicit_wildcards() {
        let mut args = request(&["demo", "root", "/bin/id", "", "two words", "путь", "*"]);
        let off = Policy::parse(nith_access::DISABLED.as_bytes(), b"").unwrap();
        assert_eq!(off.explain(&args).verdict, Verdict::Deny);
        let source = format!(
            "nith-access-1\tdoas-rs\t1\npermit\t1000\t{}\n",
            args.join("\t")
        );
        let policy = Policy::parse(source.as_bytes(), PASSWD).unwrap();
        assert_eq!(policy.explain(&args).verdict, Verdict::Authenticate);
        args.pop();
        assert_eq!(policy.explain(&args).verdict, Verdict::Deny);
        args.push("filename".into());
        assert_eq!(policy.explain(&args).verdict, Verdict::Deny);
    }

    #[test]
    fn confirmation_needs_the_same_present_record_and_authenticated_verdict() {
        let mut input = String::new();
        let mut expected = String::new();
        for verdict in [Verdict::Deny, Verdict::Authenticate, Verdict::Allow] {
            for mask in 0..16 {
                let current = std::array::from_fn(|i| (mask & (8 >> i)) != 0);
                input.push_str(if verdict == Verdict::Allow {
                    "confirm 1"
                } else {
                    "confirm 0"
                });
                for fact in current {
                    input.push_str(if fact { " 1" } else { " 0" });
                }
                input.push('\n');
                let actual = confirm(verdict, current);
                let allow = mask == 15 && verdict == Verdict::Allow;
                assert_eq!(actual, if allow { Verdict::Allow } else { Verdict::Deny });
                expected.push_str(&format!("{}\n", actual as u8));
            }
        }
        check_rattle(&input, &expected);
    }

    #[test]
    fn all_256_decisions_match_rattle() {
        let mut input = String::new();
        let mut expected = String::new();
        for mask in 0..256 {
            let bits = std::array::from_fn(|i| (mask & (128 >> i)) != 0);
            input.push_str("access");
            for bit in bits {
                input.push_str(if bit { " 1" } else { " 0" });
            }
            input.push('\n');
            expected.push_str(&format!("{}\n", decide(bits) as u8));
        }
        assert_eq!(expected.lines().filter(|v| *v == "1").count(), 1);
        assert_eq!(expected.lines().filter(|v| *v == "2").count(), 1);
        check_rattle(&input, &expected);
    }

    fn check_rattle(input: &str, expected: &str) {
        let engine =
            std::env::var_os("ACCESS_RATTLE").expect("set ACCESS_RATTLE or use make check-access");
        let mut child = Command::new(engine)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(input.as_bytes())
            .unwrap();
        let result = child.wait_with_output().unwrap();
        assert!(result.status.success());
        assert_eq!(result.stdout, expected.as_bytes());
    }
}
