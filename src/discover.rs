//! Search pinned top-level names without interpreting Nix or opening a store.
//! Candidate names never supply package versions, paths or trust anchors.
use crate::{archive, catalog, sodium};
use std::collections::BTreeSet;
use std::io::{self, Read, Write};
use std::path::Path;

const PIN: &str = include_str!("../catalog/names.pin");
const MAX_BYTES: u64 = 2 << 20;
const MAX_ROWS: usize = 65536;
const MAX_EXACT: usize = 128;
const USAGE: &str = "usage: nit discover [--names FILE] [--system PLATFORM] [--limit 1..1000] QUERY
       nit discover [--names FILE] [--system PLATFORM] --exact NAME...";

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

// The visitor can accumulate bounded results, but must wait for the full
// snapshot to pass validation before publishing them.
fn scan<'a>(
    text: &'a str,
    revision: &str,
    system: &str,
    mut visit: impl FnMut(&'a str),
) -> Result<(), String> {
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
    let mut seen = 0;
    let mut previous = "";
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
        if platform == "both" || platform == system {
            visit(name);
        }
    }
    if seen == 0 || count != seen.to_string() {
        return Err("Nixpkgs name count mismatch".into());
    }
    Ok(())
}

fn search<'a>(
    text: &'a str,
    revision: &str,
    system: &str,
    query: &str,
    limit: usize,
) -> Result<Vec<&'a str>, String> {
    // Each group stays bounded and in byte order.
    let mut matches = [Vec::new(), Vec::new(), Vec::new()];
    let needle = query.as_bytes();
    scan(text, revision, system, |name| {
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
            return;
        };
        if matches[rank].len() < limit {
            matches[rank].push(name);
        }
    })?;
    Ok(matches.into_iter().flatten().take(limit).collect())
}

fn missing<'a>(
    text: &str,
    revision: &str,
    system: &str,
    mut wanted: BTreeSet<&'a str>,
) -> Result<BTreeSet<&'a str>, String> {
    scan(text, revision, system, |name| {
        wanted.remove(name);
    })?;
    Ok(wanted)
}

fn emit(system: &str, results: &[impl AsRef<str>]) -> Result<bool, String> {
    if results.is_empty() {
        eprintln!("nit: no matching package on requested platform");
        return Ok(false);
    }
    let mut out = io::stdout().lock();
    for name in results {
        writeln!(out, "{}\t{system}\tcandidate", name.as_ref()).map_err(|e| e.to_string())?;
    }
    Ok(true)
}

pub(crate) fn run(args: &[String]) -> Result<bool, String> {
    let (mut file, mut platform, mut max) = (None, None, None);
    let mut params = args;
    while let [flag, value, tail @ ..] = params {
        let slot = match flag.as_str() {
            "--exact" => break,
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
    let native = format!("{}-linux", std::env::consts::ARCH);
    let system = platform.unwrap_or(&native);
    if !catalog::supported(system) {
        return Err(USAGE.into());
    }
    let path = Path::new(file.unwrap_or("/etc/nit/nixpkgs.names"));
    if let Some((_, names)) = params.split_first().filter(|(flag, _)| *flag == "--exact") {
        let mut wanted = BTreeSet::new();
        if max.is_some()
            || !(1..=MAX_EXACT).contains(&names.len())
            || names
                .iter()
                .any(|name| !catalog::token(name, b"_-") || !wanted.insert(name.as_str()))
        {
            return Err(USAGE.into());
        }
        let (text, revision) = load(path)?;
        let absent = missing(&text, revision, system, wanted)?;
        if !absent.is_empty() {
            let names = absent.into_iter().collect::<Vec<_>>().join(", ");
            eprintln!("nit: no exact pinned Nixpkgs candidate for {names} on {system}");
            return Ok(false);
        }
        return emit(system, names);
    }
    let [query] = params else {
        return Err(USAGE.into());
    };
    let value = max.unwrap_or("50");
    let limit = value.parse::<usize>().map_err(|_| USAGE)?;
    if !(1..=1000).contains(&limit)
        || limit.to_string() != value
        || !(1..=128).contains(&query.len())
        || query.starts_with("--")
        || !query
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
    {
        return Err(USAGE.into());
    }
    let (text, revision) = load(path)?;
    let results = search(&text, revision, system, query, limit)?;
    emit(system, &results)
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
    fn exact_batches_require_complete_names_case_and_platform() {
        let text =
            format!("nit-names-v1\t{REV}\t4\nFoo\t{ARM}\nbar\t{X86}\nfoo\tboth\nfoo-bar\tboth\n");
        let wanted = BTreeSet::from(["foo", "Foo", "bar", "foo-b", "FOO"]);
        assert_eq!(
            missing(&text, REV, X86, wanted.clone()).unwrap(),
            BTreeSet::from(["Foo", "FOO", "foo-b"])
        );
        assert_eq!(
            missing(&text, REV, ARM, wanted).unwrap(),
            BTreeSet::from(["bar", "FOO", "foo-b"])
        );
        assert!(
            missing(&text, REV, ARM, BTreeSet::from(["foo", "Foo", "foo-bar"]))
                .unwrap()
                .is_empty()
        );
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
            let bad = text.clone() + tail;
            assert!(search(&bad, REV, ARM, "foo", 1).is_err());
            assert!(missing(&bad, REV, ARM, BTreeSet::from(["foo"])).is_err());
        }
        let complete = text + "z\tboth\n";
        for bad in [
            complete.replace("\t2\n", "\t02\n"),
            complete.replace(REV, "mismatch"),
            complete.replace("names-v1", "names-v2"),
        ] {
            assert!(search(&bad, REV, X86, "foo", 1).is_err());
            assert!(missing(&bad, REV, X86, BTreeSet::from(["foo"])).is_err());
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
