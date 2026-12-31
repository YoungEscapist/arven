//! Interactive command names only. The image builder decides which applets
//! have been checked for the target system and supplies a pinned executable.
use std::collections::BTreeSet;

const LIMIT: usize = 128;

#[derive(Debug, Clone, Eq, PartialEq)]
pub struct Commands(BTreeSet<String>);

impl Commands {
    pub fn new(names: Vec<String>) -> Result<Self, String> {
        if names.len() > LIMIT {
            return Err("at most 128 uutils commands are allowed".into());
        }
        let mut unique = BTreeSet::new();
        for name in names {
            if name.is_empty()
                || name.len() > 48
                || name == "coreutils"
                || !name.as_bytes()[0].is_ascii_lowercase()
                || !name
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
            {
                return Err("invalid or reserved uutils command name".into());
            }
            if !unique.insert(name) {
                return Err("duplicate uutils command name".into());
            }
        }
        Ok(Self(unique))
    }

    pub fn plan(&self) -> Vec<u8> {
        let mut data = b"nith-uutils-1\n".to_vec();
        for name in &self.0 {
            data.extend_from_slice(b"command\t");
            data.extend_from_slice(name.as_bytes());
            data.push(b'\n');
        }
        data
    }
}
