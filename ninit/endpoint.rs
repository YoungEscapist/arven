//! Shared validation and wire encoding for Nith log paths and UNIX streams.
use std::collections::BTreeMap;

fn path(value: &str, max: usize) -> bool {
    value.len() <= max
        && !value.contains(char::is_control)
        && value.strip_prefix('/').is_some_and(|s| {
            s.split('/')
                .all(|p| !matches!(p, "" | "." | "..") && p.len() <= 255)
        })
}

// Reject ambiguous names in advance, including a file used as the parent
// directory of another endpoint. Both the compiler and PID 1 perform this.
pub fn validate<'a>(
    jobs: impl Iterator<Item = (&'a str, Option<&'a str>, Option<&'a str>)>,
) -> Result<(), String> {
    let mut names = BTreeMap::new();
    for (name, listen, log) in jobs {
        for (kind, file, max) in [("listen", listen, 107), ("log", log, 4095)] {
            let Some(file) = file else { continue };
            if !path(file, max) {
                return Err(format!("{name}: invalid absolute {kind} path {file:?}"));
            }
            if let Some(other) = names.insert(file, name) {
                return Err(format!(
                    "{name}: {kind} path {file:?} already used by {other}"
                ));
            }
        }
    }
    for (file, name) in &names {
        for (i, _) in file.match_indices('/').skip(1) {
            if let Some(other) = names.get(&file[..i]) {
                return Err(format!(
                    "{name}: parent of {file:?} is an endpoint of {other}"
                ));
            }
        }
    }
    Ok(())
}

// ninit-4 follows the entire variable-length ninit-3 credentials block.
// The first three fields are reserved for isolation and resource limits.
pub fn append(output: &mut String, listen: Option<&str>) {
    output.push_str("\0\0");
    output.push('0');
    output.push('\0');
    output.push('0');
    output.push('\0');
    output.push_str(listen.unwrap_or(""));
}

pub fn read(fields: &[&str], first: usize) -> Result<(Option<String>, usize), String> {
    let Some(["", "0", "0", path, ..]) = fields.get(first..) else {
        return Err("unsupported or truncated ninit-4 extension".into());
    };
    Ok(((!path.is_empty()).then(|| path.to_string()), first + 4))
}
