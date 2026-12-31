//! Strict structural checks only. Signed selection is handled in lock.rs.
pub const MAX_BYTES: usize = 1 << 20;
pub const NIX32: &[u8] = b"0123456789abcdfghijklmnpqrsvwxyz";

#[derive(Debug)]
pub struct Package<'a> {
    pub system: &'a str,
    pub attr: &'a str,
    pub version: &'a str,
    pub path: &'a str,
}

#[derive(Debug)]
pub struct Catalog<'a> {
    pub revision: &'a str,
    pub rows: Vec<Package<'a>>,
}

pub fn supported(system: &str) -> bool {
    matches!(system, "x86_64-linux" | "aarch64-linux")
}

// v1 only indexes a subset of nixpkgs names. No escapes, aliases or nested sets.
pub(crate) fn token(s: &str, extra: &[u8]) -> bool {
    (1..=128).contains(&s.len())
        && s.as_bytes()[0].is_ascii_alphanumeric()
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || extra.contains(&b))
}

pub fn store_path(path: &str) -> bool {
    let Some((hash, name)) = path
        .strip_prefix("/nix/store/")
        .and_then(|s| s.split_once('-'))
    else {
        return false;
    };
    hash.len() == 32 && hash.bytes().all(|b| NIX32.contains(&b)) && token(name, b"._+-?=")
}

fn row(line: &str) -> Option<Package<'_>> {
    let mut fields = line.split('\t');
    let system = fields.next()?;
    let attr = fields.next()?;
    let version = fields.next()?;
    let path = fields.next()?;
    (fields.next().is_none()
        && supported(system)
        && token(attr, b"_-")
        && token(version, b"._+-")
        && store_path(path))
    .then_some(Package {
        system,
        attr,
        version,
        path,
    })
}

pub(crate) fn valid_revision(revision: &str) -> bool {
    revision.len() == 40
        && revision
            .bytes()
            .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

pub fn parse(input: &str) -> Result<Catalog<'_>, String> {
    if input.len() > MAX_BYTES {
        return Err("index exceeds 1 MiB".into());
    }
    let body = input.strip_suffix('\n').ok_or("missing final LF")?;
    let mut lines = body.split('\n');
    let mut header = lines.next().unwrap().split('\t');
    let (Some("nit-index-v1"), Some(revision), Some(count), None) =
        (header.next(), header.next(), header.next(), header.next())
    else {
        return Err("invalid or unsupported index header".into());
    };
    if !valid_revision(revision) {
        return Err("invalid nixpkgs revision".into());
    }
    if count.starts_with('0') || !count.bytes().all(|b| b.is_ascii_digit()) {
        return Err("expected positive canonical row count".into());
    }
    let count: usize = count.parse().map_err(|_| "invalid row count")?;
    // Never allocate based on a count supplied by the file.
    let mut rows = Vec::new();
    let mut previous = None;
    for (i, line) in lines.enumerate() {
        let n = i + 2;
        let package = row(line).ok_or_else(|| format!("invalid package at line {n}"))?;
        let key = (package.system, package.attr);
        if previous.is_some_and(|p| p >= key) {
            return Err(format!("duplicate or unordered key at line {n}"));
        }
        previous = Some(key);
        rows.push(package);
    }
    if rows.len() != count {
        return Err("row count mismatch".into());
    }
    Ok(Catalog { revision, rows })
}

#[cfg(test)]
mod tests {
    use super::*;
    const SAMPLE: &str = include_str!("../catalog/small.tsv");

    #[test]
    fn sample_covers_both_systems() {
        let c = parse(SAMPLE).unwrap();
        assert_eq!(c.rows.len(), 12);
        for system in ["aarch64-linux", "x86_64-linux"] {
            assert_eq!(c.rows.iter().filter(|p| p.system == system).count(), 6);
        }
    }

    #[test]
    fn validates_header_count_and_encoding() {
        let (_, tail) = SAMPLE.split_once('\n').unwrap();
        for bad in [
            SAMPLE.replace("nit-index-v1", "nit-index-v2"),
            SAMPLE.replace("1fbe61", "1FBE61"),
            SAMPLE.replace("\t12\n", "\t012\n"),
            SAMPLE.replace("\t12\n", "\t+12\n"),
            SAMPLE.replace("\t12\n", "\t0\n"),
            SAMPLE.replace("\t12\n", "\t18446744073709551615\n"),
            SAMPLE.replace('\n', "\r\n"),
            SAMPLE.trim_end().to_owned(),
            format!("{}\n", SAMPLE),
            tail.to_owned(),
            "x".repeat(MAX_BYTES + 1),
        ] {
            assert!(parse(&bad).is_err());
        }
    }

    #[test]
    fn validates_all_rows_before_use() {
        for (from, to) in [
            ("x86_64-linux", "any"),
            ("busybox\t", "hello\t"), // unordered
            ("busybox\t", "fd\t"),    // duplicate
            ("busybox\t", "busy.box\t"),
            ("1.37.0\t", "1\x1b\t"),
            ("1.37.0\t", "\t"),
            ("1.37.0\t", "1\t2\t"),
            ("/nix/store/", "/nix/../"),
            ("/nix/store/", "/nix/store/1"),
            ("lnk32bvsm", "enk32bvsm"),
            ("-busybox-1", "-../../bad-1"),
            ("-tree-2.3.2", "-"),
        ] {
            let bad = SAMPLE.replacen(from, to, 1);
            assert_ne!(bad, SAMPLE);
            assert!(parse(&bad).is_err(), "{from:?} => {to:?}");
        }
    }
}
