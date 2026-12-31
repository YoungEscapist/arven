//! System-only access proposals. Compiling a proposal never grants privileges.
use std::collections::{BTreeMap, BTreeSet};

pub const DISABLED: &str = "nith-access-1\tnone\t0\n";
pub const MAX_RULES: usize = 64;
pub const LIMIT: usize = 65536;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Access {
    provider: String,
    rules: BTreeMap<Vec<String>, bool>,
}

fn name(s: &str) -> bool {
    s.len() <= 32
        && s.as_bytes().first().is_some_and(u8::is_ascii_lowercase)
        && s.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
}

fn valid_path(path: &str) -> bool {
    path.len() <= 255
        && [
            "/bin/",
            "/sbin/",
            "/usr/bin/",
            "/usr/sbin/",
            "/libexec/nixith/",
        ]
        .iter()
        .any(|prefix| {
            path.strip_prefix(prefix).is_some_and(|s| {
                s.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric)
                    && s.bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"._-+".contains(&b))
            })
        })
}

fn number(text: &str) -> Result<u32, String> {
    text.parse::<u32>()
        .ok()
        .filter(|n| n.to_string() == text && *n != u32::MAX)
        .ok_or_else(|| "invalid numeric ID in system passwd".to_owned())
}

pub fn accounts(data: &[u8]) -> Result<BTreeMap<&str, u32>, String> {
    if data.len() > LIMIT || data.contains(&0) || data.contains(&b'\r') {
        return Err("invalid or oversized system passwd".into());
    }
    let text = std::str::from_utf8(data).map_err(|_| "invalid system passwd encoding")?;
    let mut ids = BTreeSet::new();
    let mut users = BTreeMap::new();
    for row in text.split_terminator('\n') {
        let fields = row.split(':').collect::<Vec<_>>();
        let [user, _, uid, gid, _, _, _] = fields.as_slice() else {
            return Err("invalid account in system passwd".into());
        };
        let (uid, gid) = (number(uid)?, number(gid)?);
        if !name(user)
            || (*user == "root") != (uid == 0)
            || (uid == 0) != (gid == 0)
            || users.insert(*user, uid).is_some()
            || !ids.insert(uid)
        {
            return Err("ambiguous or invalid system account".into());
        }
    }
    if users.get("root") != Some(&0) {
        return Err("missing system root account".into());
    }
    Ok(users)
}

impl Access {
    pub fn new(provider: String, rules: Vec<(bool, Vec<String>)>) -> Result<Self, String> {
        if !matches!(provider.as_str(), "none" | "doas-rs" | "sudo-rs") {
            return Err("expected access provider none, doas-rs or sudo-rs".into());
        }
        if (provider == "none") != rules.is_empty() || rules.len() > MAX_RULES {
            return Err(
                "disabled access requires no rules, other providers require 1 to 64".into(),
            );
        }
        let mut table = BTreeMap::new();
        for (permit, rule) in rules {
            let [from, to, command, args @ ..] = rule.as_slice() else {
                return Err(
                    "expected subject, target, absolute command and optional arguments".into(),
                );
            };
            if !name(from)
                || from == "root"
                || from == "nobody"
                || to != "root"
                || !valid_path(command)
                || args.len() > 16
                || args
                    .iter()
                    .any(|s| s.len() > 256 || s.chars().any(char::is_control))
            {
                return Err("invalid access subject, target, command or arguments".into());
            }
            if table.insert(rule, permit).is_some() {
                return Err("duplicate or conflicting access rule".into());
            }
        }
        Ok(Self {
            provider,
            rules: table,
        })
    }

    pub fn compile(&self, etc: &BTreeMap<String, Vec<u8>>) -> Result<Vec<u8>, String> {
        if self.provider == "none" {
            return Ok(DISABLED.as_bytes().to_vec());
        }
        let users = accounts(
            etc.get("passwd")
                .ok_or("access requires passwd in system.etc")?,
        )?;
        let mut plan = format!("nith-access-1\t{}\t{}\n", self.provider, self.rules.len());
        for (row, permit) in &self.rules {
            let uid = users
                .get(row[0].as_str())
                .ok_or("unknown access subject in system passwd")?;
            if !(1000..=59999).contains(uid) {
                return Err("access requires a regular login account".into());
            }
            let decision = if *permit { "permit" } else { "deny" };
            plan.push_str(&format!("{decision}\t{uid}\t{}\n", row.join("\t")));
            if plan.len() > LIMIT {
                return Err("compiled access plan exceeds 64 KiB".into());
            }
        }
        Ok(plan.into_bytes())
    }
}
