//! Shared representation and wire format for the Nith compiler and PID 1.
//! No user or group database is consulted, including in the post-fork child.
use std::fmt::Write as _;
use std::path::Path;

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Identity {
    pub uid: u32,
    pub gid: u32,
    pub groups: Vec<u32>,
}

/// None on a job means inherit the manager's environment and identity.
/// Some always supplies the entire environment, even if it is empty.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Credentials {
    pub identity: Option<Identity>,
    pub env: Vec<String>,
}

pub fn check_cwd(value: &str) -> Result<(), String> {
    if !Path::new(value).is_absolute() || value.contains(char::is_control) {
        return Err("cwd requires an absolute path without control characters".into());
    }
    Ok(())
}

pub fn id(value: &str) -> Result<u32, String> {
    // All-ones means "leave unchanged" to setresuid/setresgid.
    value
        .parse::<u32>()
        .ok()
        .filter(|&n| n < u32::MAX && value.bytes().all(|c| c.is_ascii_digit()))
        .ok_or_else(|| format!("expected numeric id 0..4294967294, got {value:?}"))
}

pub fn key(entry: &str) -> &str {
    entry.split_once('=').map_or("", |(name, _)| name)
}

impl Credentials {
    pub fn validate(&self) -> Result<(), String> {
        if let Some(identity) = &self.identity {
            let groups = &identity.groups;
            if identity.uid == u32::MAX || identity.gid == u32::MAX || groups.contains(&u32::MAX) {
                return Err("invalid uid or gid".into());
            }
            if groups.len() > 65536 || groups.windows(2).any(|p| p[0] >= p[1]) {
                return Err("groups must be unique and sorted (at most 65536)".into());
            }
        }
        let mut previous = "";
        for entry in &self.env {
            let name = key(entry);
            if name.is_empty()
                || !name.bytes().enumerate().all(|(i, b)| {
                    b.is_ascii_alphabetic() || b == b'_' || (i != 0 && b.is_ascii_digit())
                })
                || entry.contains(char::is_control)
            {
                return Err("env requires NAME=value without control characters".into());
            }
            if name == "UNIT_SV_LISTEN_FD" {
                return Err("UNIT_SV_LISTEN_FD is reserved for listening sockets".into());
            }
            if name == "UNIT_SV_READY_FD" {
                return Err("UNIT_SV_READY_FD is reserved for readiness".into());
            }
            if name <= previous {
                return Err(format!("duplicate or unordered env name {name}"));
            }
            previous = name;
        }
        Ok(())
    }

    /// The extension follows the three ninit-2 restart fields. A dash in
    /// envc distinguishes inheritance from an explicitly empty environment.
    pub fn append(output: &mut String, settings: Option<&Self>) {
        let identity = settings.and_then(|s| s.identity.as_ref());
        if let Some(identity) = identity {
            write!(
                output,
                "\0{}\0{}\0{}",
                identity.uid,
                identity.gid,
                identity.groups.len()
            )
            .unwrap();
        } else {
            output.push_str("\0\0\0");
            output.push('0');
        }
        let Some(settings) = settings else {
            output.push_str("\0-");
            return;
        };
        write!(output, "\0{}", settings.env.len()).unwrap();
        if let Some(identity) = identity {
            for gid in &identity.groups {
                write!(output, "\0{gid}").unwrap();
            }
        }
        for entry in &settings.env {
            output.push('\0');
            output.push_str(entry);
        }
    }

    /// Validate metadata and return the index of the first command field.
    pub fn read(fields: &[&str]) -> Result<(Option<Self>, usize), String> {
        let invalid = "invalid ninit-3 credentials";
        let fixed = 18;
        if fields.len() < fixed {
            return Err(invalid.into());
        }
        if fields[17] == "-" {
            if fields[14..17] != ["", "", "0"] {
                return Err(invalid.into());
            }
            return Ok((None, fixed));
        }
        let count = |s: &str| {
            s.parse::<usize>()
                .ok()
                .filter(|n| n.to_string() == s)
                .ok_or(invalid)
        };
        let groups = count(fields[16])?;
        let envc = count(fields[17])?;
        if groups > 65536 || groups > fields.len() - fixed || envc > fields.len() - fixed - groups {
            return Err(invalid.into());
        }
        let first = fixed + groups + envc;
        let number = |s: &str| id(s).ok().filter(|n| n.to_string() == s).ok_or(invalid);
        let identity = if fields[14].is_empty() && fields[15].is_empty() && groups == 0 {
            None
        } else {
            Some(Identity {
                uid: number(fields[14])?,
                gid: number(fields[15])?,
                groups: fields[fixed..fixed + groups]
                    .iter()
                    .map(|s| number(s))
                    .collect::<Result<_, _>>()?,
            })
        };
        let settings = Self {
            identity,
            env: fields[fixed + groups..first]
                .iter()
                .map(|s| s.to_string())
                .collect(),
        };
        settings.validate()?;
        Ok((Some(settings), first))
    }
}
