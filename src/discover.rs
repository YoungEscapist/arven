//! Search pinned top-level names without interpreting Nix or opening a store.
//! Candidate names never supply package versions, paths or trust anchors.
use crate::{archive, catalog, sodium};
use std::io::{self, Read, Write};
use std::path::Path;

const PIN: &str = include_str!("../catalog/names.pin");
const MAX_BYTES: u64 = 2 << 20;
const MAX_ROWS: usize = 65536;
const USAGE: &str =
    "usage: nit discover [--names FILE] [--system PLATFORM] [--limit 1..1000] QUERY";

fn load(path: &Path) -> Result<(String, &'static str), String> {
    let (version, checksum) = PIN.trim_end().split_once('\t').ok_or("invalid names pin")?;
    let (file, len) = archive::input(path, "Nixpkgs names", MAX_BYTES)?;
    let mut bytes = Vec::with_capacity(len as usize);
    file.take(MAX_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(|e| e.to_string())?;
    if bytes.len() as u64 != len || sodium::sha256_nix32(&bytes)? != checksum {
        return Err("names snapshot does not match the pinned Nixpkgs data".into());
    }
    Ok((
        String::from_utf8(bytes).map_err(|_| "non-UTF8 names")?,
        version,
    ))
}

fn search<'a>(
    text: &'a str,
    revision: &str,
    system: &str,
    query: &str,
    limit: usize,
) -> Result<Vec<&'a str>, String> {
    let mut lines = text
        .strip_suffix('\n')
        .ok_or("missing final LF")?
        .split('\n');
    let header = lines.next().unwrap();
    let mut fields = header.split('\t');
    if !catalog::valid_revision(revision)
        || fields.next() != Some("nit-names-v1")
        || fields.next() != Some(revision)
    {
        return Err("invalid Nixpkgs names revision or format".into());
    }
    let count = fields.next().ok_or("missing name count")?;
    if fields.next().is_some() {
        return Err("unexpected names header field".into());
    }
    // Keep at most three bounded groups, already in byte order. No allocation
    // based on the input count and no partial output before the last record.
    let mut matches = [Vec::new(), Vec::new(), Vec::new()];
    let mut seen = 0;
    let mut previous = "";
    let needle = query.as_bytes();
    for line in lines {
        let (name, platform) = line.split_once('\t').ok_or("malformed name row")?;
        if seen == MAX_ROWS
            || !catalog::token(name, b"_-")
            || name <= previous
            || !(platform == "both" || catalog::supported(platform))
        {
            return Err(format!("invalid name row {}", seen + 2));
        }
        seen += 1;
        previous = name;
        if platform != "both" && platform != system {
            continue;
        }
        let bytes = name.as_bytes();
        let rank = if bytes.eq_ignore_ascii_case(needle) {
            0
        } else if bytes
            .get(..needle.len())
            .is_some_and(|s| s.eq_ignore_ascii_case(needle))
        {
            1
        } else if matches[2].len() < limit
            && bytes
                .windows(needle.len())
                .any(|s| s.eq_ignore_ascii_case(needle))
        {
            2
        } else {
            continue;
        };
        if matches[rank].len() < limit {
            matches[rank].push(name);
        }
    }
    if seen == 0 || count != seen.to_string() {
        return Err("Nixpkgs name count mismatch".into());
    }
    Ok(matches.into_iter().flatten().take(limit).collect())
}

pub(crate) fn run(args: &[String]) -> Result<bool, String> {
    let (mut file, mut platform, mut max) = (None, None, None);
    let mut params = args;
    while let [flag, value, tail @ ..] = params {
        let slot = match flag.as_str() {
            "--names" => &mut file,
            "--system" => &mut platform,
            "--limit" => &mut max,
            _ => return Err(USAGE.into()),
        };
        if value.is_empty() || value.starts_with("--") || slot.replace(value.as_str()).is_some() {
            return Err(USAGE.into());
        }
        params = tail;
    }
    let [query] = params else {
        return Err(USAGE.into());
    };
    let native = format!("{}-linux", std::env::consts::ARCH);
    let system = platform.unwrap_or(&native);
    let value = max.unwrap_or("50");
    let limit = value.parse::<usize>().map_err(|_| USAGE)?;
    if !catalog::supported(system)
        || !(1..=1000).contains(&limit)
        || limit.to_string() != value
        || !(1..=128).contains(&query.len())
        || query.starts_with("--")
        || !query
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
    {
        return Err(USAGE.into());
    }
    let (text, revision) = load(Path::new(file.unwrap_or("/etc/nit/nixpkgs.names")))?;
    let results = search(&text, revision, system, query, limit)?;
    let mut out = io::stdout().lock();
    for name in &results {
        writeln!(out, "{name}\t{system}\tcandidate").map_err(|e| e.to_string())?;
    }
    Ok(!results.is_empty())
}

#[cfg(test)]
mod tests {
    use super::*;
    const REV: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    const X86: &str = "x86_64-linux";
    const ARM: &str = "aarch64-linux";

    #[test]
    fn exact_then_prefix_then_substring_and_no_platform_leak() {
        let text = format!(
            "nit-names-v1\t{REV}\t6\n\
                            afoo\tboth\nfoo\tboth\nfoo-bar\t{X86}\nfoobar\t{ARM}\n\
                            libFoo\tboth\nother\tboth\n"
        );
        assert_eq!(
            search(&text, REV, X86, "FOO", 2).unwrap(),
            ["foo", "foo-bar"]
        );
        assert_eq!(
            search(&text, REV, ARM, "fOo", 8).unwrap(),
            ["foo", "foobar", "afoo", "libFoo"]
        );
        assert!(search(&text, REV, ARM, "missing", 8).unwrap().is_empty());
    }

    #[test]
    fn malformed_tail_invalidates_even_a_full_result() {
        let text = format!("nit-names-v1\t{REV}\t2\nfoo\tboth\n");
        for tail in [
            "x\tother\n",
            "a\tboth\n",
            "foo\tboth\n",
            "z.nz\tboth\n",
            "xyz\tboth",
            "xy\tboth\n\n",
            "xy\tboth\textra\n",
            "",
            "a\tboth\r\n",
        ] {
            assert!(search(&(text.clone() + tail), REV, ARM, "foo", 1).is_err());
        }
        let complete = text + "z\tboth\n";
        for bad in [
            complete.replace("\t2\n", "\t02\n"),
            complete.replace(REV, "mismatch"),
            complete.replace("names-v1", "names-v2"),
        ] {
            assert!(search(&bad, REV, X86, "foo", 1).is_err());
        }
    }

    #[test]
    fn pin_matches_repository_revision() {
        let (revision, hash) = PIN.trim_end().split_once('\t').unwrap();
        assert!(catalog::valid_revision(revision));
        assert!(include_str!("../nixpkgs.json").contains(&format!("\"rev\": \"{revision}\"")));
        let digits = hash.strip_prefix("sha256:").unwrap();
        assert_eq!(digits.len(), 52);
        assert!(digits.bytes().all(|b| catalog::NIX32.contains(&b)));
    }
}
