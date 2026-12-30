//! A Nith selection is user input, never a source of recipes, paths or keys.
use super::{catalog, recipe};
use std::collections::BTreeMap;
use std::io::Read;

const MAX_REQUEST: u64 = 4096;
const INVALID: &str = "invalid nith-source-options-1 request";

pub(super) fn read(stream: impl Read) -> Result<String, String> {
    let mut text = String::new();
    stream
        .take(MAX_REQUEST + 1)
        .read_to_string(&mut text)
        .map_err(|_| INVALID)?;
    if text.len() as u64 > MAX_REQUEST {
        return Err("Nith source options exceed 4096 bytes".into());
    }
    Ok(text)
}

pub(super) struct Selection<'a> {
    pub package: &'a str,
    pub build: &'a str,
    pub system: &'a str,
    pub flags: BTreeMap<&'a str, bool>,
}

pub(super) fn parse(text: &str) -> Result<Selection<'_>, String> {
    let mut lines = text.strip_suffix('\n').ok_or(INVALID)?.split('\n');
    let header = lines.next().ok_or(INVALID)?.split('\t').collect::<Vec<_>>();
    let ["nith-source-options-1", package, build, system, count] = header.as_slice() else {
        return Err(INVALID.into());
    };
    if !catalog::token(package, b"_-") || !catalog::supported(build) || !catalog::supported(system)
    {
        return Err(INVALID.into());
    }
    let mut flags = BTreeMap::new();
    for row in lines {
        let fields = row.split('\t').collect::<Vec<_>>();
        let ["flag", name, state @ ("0" | "1")] = fields.as_slice() else {
            return Err(INVALID.into());
        };
        if flags.len() >= recipe::MAX_FLAGS
            || !catalog::token(name, b"_-")
            || flags.last_key_value().is_some_and(|(last, _)| last >= name)
        {
            return Err(INVALID.into());
        }
        flags.insert(*name, *state == "1");
    }
    if flags.len().to_string() != *count {
        return Err(INVALID.into());
    }
    Ok(Selection {
        package,
        build,
        system,
        flags,
    })
}
