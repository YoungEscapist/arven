//! Input formats for the unprivileged self inspector.
use crate::{input::read, policy::Policy};
use nith_lang::parser::{parse, Declaration};
use std::collections::BTreeMap;

pub(super) struct Source<'a> {
    path: &'a str,
    nith: bool,
}

pub(super) fn arguments(args: &[String]) -> Result<(Source<'_>, &[String]), String> {
    let bad = "invalid request, use --help";
    let (nith, tail) = match args {
        [flag, tail @ ..] if flag == "--nith" => (true, tail),
        _ => (false, args),
    };
    let (path, rest) = tail.split_first().ok_or(bad)?;
    if path.is_empty() || path.starts_with('-') {
        return Err(bad.into());
    }
    Ok((Source { path, nith }, rest))
}

pub(super) fn query(args: &[String]) -> Result<Option<&[String]>, String> {
    match args {
        [] => Ok(None),
        [sep, rest @ ..] if sep == "--" && !rest.is_empty() => Ok(Some(rest)),
        _ => Err("invalid request, use --help".into()),
    }
}

pub(super) struct Comparison<'a> {
    pub before: Option<Source<'a>>,
    pub after: Source<'a>,
    pub request: Option<&'a [String]>,
}

pub(super) fn comparison(args: &[String]) -> Result<Comparison<'_>, String> {
    if args.first().is_some_and(|s| s == "--between-nith") {
        let bad = "invalid request, use --help";
        let [_, old, new, extra @ ..] = args else {
            return Err(bad.into());
        };
        if [old, new]
            .iter()
            .any(|name| name.is_empty() || name.starts_with('-'))
        {
            return Err(bad.into());
        }
        return Ok(Comparison {
            before: Some(Source {
                path: old,
                nith: true,
            }),
            after: Source {
                path: new,
                nith: true,
            },
            request: query(extra)?,
        });
    }
    let (after, extra) = arguments(args)?;
    Ok(Comparison {
        before: None,
        after,
        request: query(extra)?,
    })
}

impl Source<'_> {
    pub fn scope(&self) -> &'static str {
        if self.nith {
            "Nith: system.access only (imports ignored)\n"
        } else {
            ""
        }
    }

    pub fn load(&self, passwd: &[u8]) -> Result<Policy, String> {
        let data = read(self.path, false)?;
        if self.nith {
            from_entry(&data, passwd)
        } else {
            Policy::parse(&data, passwd)
        }
    }
}

pub(super) fn from_entry(data: &[u8], passwd: &[u8]) -> Result<Policy, String> {
    // Use the parser for a single module, never the project loader. Imported
    // modules cannot declare system. Do not echo tokens from an untrusted file.
    let bad = "invalid Nith entry";
    let text = std::str::from_utf8(data).map_err(|_| bad)?;
    let mut system = None;
    for item in parse(text).map_err(|_| bad)? {
        if let Declaration::System(value) = item.declaration {
            if system.replace(value).is_some() {
                return Err("multiple system declarations".into());
            }
        }
    }
    let system = system.ok_or("missing system declaration")?;
    let access = system.access.ok_or("missing system.access")?;
    let mut etc = BTreeMap::new();
    for file in system.etc {
        if file == "passwd" && etc.insert(file, passwd.to_vec()).is_some() {
            return Err("duplicate passwd in system.etc".into());
        }
    }
    Policy::parse(&access.compile(&etc)?, passwd)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{example, nith_access, policy::Verdict};

    const PASSWD: &[u8] = b"root:x:0:0::/:/bin/sh\ndemo:x:1000:1000::/home/demo:/bin/sh\n";

    #[test]
    fn current_example_and_full_entry_use_the_same_rules() {
        let text = example(PASSWD, 1000, &[]).unwrap();
        for entry in [
            text.as_str(),
            include_str!("../configs/console/next-tools.nith"),
        ] {
            let policy = from_entry(entry.as_bytes(), PASSWD).unwrap();
            let query = ["/bin/id".into(), "-u".into()];
            assert_eq!(
                policy.explain_uid(1000, &query).verdict,
                Verdict::Authenticate
            );
            assert_eq!(policy.explain_uid(1001, &query).verdict, Verdict::Deny);
            assert_eq!(policy.explain_uid(1000, &query[..1]).verdict, Verdict::Deny);
        }
        let sudo = text.replace("doas-rs", "sudo-rs");
        assert_eq!(
            from_entry(sudo.as_bytes(), PASSWD).unwrap().provider,
            "sudo-rs"
        );
        let off = br#"system { hostname = "off" init = ninit access = { provider = none } }"#;
        let disabled = from_entry(off, PASSWD).unwrap();
        let other = Policy::parse(nith_access::DISABLED.as_bytes(), PASSWD).unwrap();
        assert_eq!(crate::diff::render(&disabled, &other, 1000).0, 0);
    }

    #[test]
    fn absent_ambiguous_or_malformed_rules_are_not_a_disabled_provider() {
        let text = example(PASSWD, 1000, &[]).unwrap();
        for malformed in [
            String::new(),
            "import \"missing.nith\"".into(),
            "system { hostname = \"none\" init = ninit }".into(),
            text.repeat(2),
            text.replace("\"passwd\"", "\"passwd\", \"passwd\""),
            text.replace("\"passwd\"", "\"group\""),
            text.replace("\"demo\"", "\"unknown\""),
            text.replace("doas-rs", "none"),
            text.replace("deny", "permit"),
            text.replace("access", "do_not_print_me"),
            text.replace("/bin/id", "/tmp/bad"),
        ] {
            let err = from_entry(malformed.as_bytes(), PASSWD).err().unwrap();
            assert!(!err.contains("do_not_print_me"));
        }
        assert!(from_entry(&[0xff], PASSWD).is_err());
        assert!(from_entry(text.as_bytes(), b"").is_err());
    }

    #[test]
    fn comparison_selects_two_explicit_entries_or_the_system_and_one_file() {
        let args = [
            "--between-nith",
            "old proposal",
            "other",
            "--",
            "/bin/id",
            "",
            "-g",
        ]
        .map(String::from);
        let pair = comparison(&args).unwrap();
        let before = pair.before.unwrap();
        assert!(before.nith && pair.after.nith);
        assert_eq!((before.path, pair.after.path), ("old proposal", "other"));
        assert_eq!(pair.request.unwrap(), ["/bin/id", "", "-g"]);
        let args = ["only.plan", "--", "/bin/sh"].map(String::from);
        let single = comparison(&args).unwrap();
        assert!(single.before.is_none() && !single.after.nith);
        assert_eq!(single.request.unwrap(), ["/bin/sh"]);
        for request in [
            "--between-nith",
            "--between-nith one",
            "--between-nith --nith two",
            "--between-nith one --passwd file",
            "--between-nith one two --",
            "--between-nith one two extra",
            "--nith one --",
            "one --nith two",
        ] {
            let words = request
                .split_whitespace()
                .map(String::from)
                .collect::<Vec<_>>();
            assert!(comparison(&words).is_err());
        }
    }

    #[test]
    fn explicit_format_with_one_path() {
        for args in [
            "",
            "--nith",
            "--nith -",
            "--nith --nith file",
            "-f entry",
            "--",
        ] {
            let words = args
                .split_whitespace()
                .map(str::to_owned)
                .collect::<Vec<_>>();
            assert!(arguments(&words).is_err());
        }
        let args = ["a.nith".into()];
        assert!(!arguments(&args).unwrap().0.nith);
        let args = [
            "--nith".into(),
            "a plan".into(),
            "--".into(),
            "/bin/id".into(),
        ];
        let (source, query) = arguments(&args).unwrap();
        assert!(source.nith);
        assert_eq!(source.path, "a plan");
        assert_eq!(query, ["--", "/bin/id"]);
    }
}
