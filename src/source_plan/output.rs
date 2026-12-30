use super::recipe::{self, Node, Recipe};
use crate::{archive, catalog, nar, nar_dump, sodium};
use std::collections::BTreeSet;
use std::io::{self, Read};
use std::path::{Path, PathBuf};

const NIX: &[u8] = b"/nix/";
const STORE: &[u8] = b"/nix/store/";

pub(super) fn verify(recipe: &Recipe<'_>, inputs: &Path) -> Result<String, String> {
    let root = &recipe.nodes[recipe.root];
    read_nar(root, inputs)?;
    Ok(format!(
        "verified-output\t{}\t{}\t{}\t{}\n",
        recipe.root, root.output, root.digest, root.size
    ))
}

pub(super) fn read_nar(root: &Node<'_>, inputs: &Path) -> Result<Vec<u8>, String> {
    let path = inputs.join(format!("{}.nar", &root.digest["sha256:".len()..]));
    let (file, len) = archive::input(&path, "output NAR", recipe::MAX_FILE)?;
    if len != root.size {
        return Err(format!("output NAR size mismatch: {}", path.display()));
    }
    let mut data = Vec::with_capacity(len as usize);
    file.take(len + 1)
        .read_to_end(&mut data)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    verify_bytes(&data, root.size, root.digest, &root.refs)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(data)
}

pub(super) fn pack(recipe: &Recipe<'_>, tree: &Path) -> Result<Vec<u8>, String> {
    let root = &recipe.nodes[recipe.root];
    let path_error = |e| format!("{}: {e}", tree.display());
    let absolute = std::path::absolute(tree).map_err(path_error)?;
    let mut path = PathBuf::new();
    // Check ancestors as well as the root. Reconstruct the path so a trailing
    // slash cannot turn symlink_metadata into an implicit symlink traversal.
    for part in absolute.components() {
        path.push(part);
        if !path.symlink_metadata().map_err(path_error)?.is_dir() {
            return Err(format!(
                "expected a real output directory: {}",
                path.display()
            ));
        }
    }

    dump_nar(root, &path)
}

pub(super) fn dump_nar(root: &Node<'_>, tree: &Path) -> Result<Vec<u8>, String> {
    let path_error = |e| format!("{}: {e}", tree.display());
    // The parser bounds root.size to 16 MiB. Keep precisely the authenticated
    // bytes in memory until all checks pass and stdout can be written.
    let mut data = Vec::with_capacity(root.size as usize);
    nar_dump::serialize(tree, root.size, |bytes| {
        data.extend_from_slice(bytes);
        Ok(())
    })
    .map_err(path_error)?;
    verify_bytes(&data, root.size, root.digest, &root.refs)
        .map_err(|e| format!("{}: {e}", tree.display()))?;
    Ok(data)
}

fn verify_bytes(
    data: &[u8],
    size: u64,
    hash: &str,
    expected: &BTreeSet<&str>,
) -> Result<(), String> {
    if data.len() as u64 != size || sodium::sha256_nix32(data)? != hash {
        return Err("output NAR hash or size mismatch".into());
    }
    // Both buffers are bounded by the authenticated archive size. Keep the
    // parsed stream bound to the exact bytes that passed the hash check.
    let mut payload = Vec::new();
    let mut seen = BTreeSet::new();
    let mut check = |absolute: &[u8]| {
        let path = store_path(absolute)?;
        let Some(&known) = expected.get(path) else {
            return Err(invalid(format!("unexpected output store reference {path}")));
        };
        seen.insert(known);
        Ok(())
    };
    nar::inspect(data, size, |kind, reader| {
        payload.clear();
        reader.read_to_end(&mut payload)?;
        match kind {
            nar::Contents::Regular => scan_contents(&payload, &mut check),
            nar::Contents::Symlink if payload.starts_with(STORE) => check(&payload),
            nar::Contents::Symlink => scan_contents(&payload, &mut |_| {
                Err(invalid("ambiguous store reference in symlink target"))
            }),
        }
    })
    .map_err(|e| format!("invalid output NAR: {e}"))?;
    if let Some(missing) = expected.difference(&seen).next() {
        return Err(format!("missing output store reference {missing}"));
    }
    Ok(())
}

fn invalid(message: impl Into<String>) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message.into())
}

fn delimiter(byte: u8) -> bool {
    byte.is_ascii_whitespace()
        || matches!(
            byte,
            0 | b'"'
                | b'\''
                | b'`'
                | b':'
                | b';'
                | b','
                | b'('
                | b')'
                | b'['
                | b']'
                | b'{'
                | b'}'
                | b'<'
                | b'>'
                | b'|'
                | b'&'
        )
}

fn scan_contents(
    payload: &[u8],
    check: &mut impl FnMut(&[u8]) -> io::Result<()>,
) -> io::Result<()> {
    for (offset, marker) in payload.windows(NIX.len()).enumerate() {
        if marker != NIX {
            continue;
        }
        let path = &payload[offset..];
        if !path.starts_with(STORE) {
            let mut parts = path[NIX.len()..]
                .split(|&b| b == b'/')
                .skip_while(|part| part.is_empty() || *part == b".");
            if parts.next() == Some(b"store") && parts.next().is_some() {
                return Err(invalid("noncanonical output store reference prefix"));
            }
            continue;
        }
        if offset != 0
            && !delimiter(payload[offset - 1])
            && !matches!(payload[offset - 1], b'!' | b'=')
        {
            return Err(invalid("ambiguous store reference in file contents"));
        }
        let end = path
            .iter()
            .position(|&b| delimiter(b))
            .unwrap_or(path.len());
        check(&path[..end])?;
    }
    Ok(())
}

fn store_path(absolute: &[u8]) -> io::Result<&str> {
    let mut parts = absolute[STORE.len()..].split(|&b| b == b'/');
    let root = parts.next().unwrap();
    if parts.any(|part| part.is_empty() || part == b"." || part == b"..") {
        return Err(invalid("noncanonical output store reference suffix"));
    }
    let path = std::str::from_utf8(&absolute[..STORE.len() + root.len()])
        .map_err(|_| invalid("invalid output store reference"))?;
    if !catalog::store_path(path) {
        return Err(invalid("invalid output store reference"));
    }
    Ok(path)
}

#[cfg(test)]
mod tests {
    use super::*;

    const CAPTURE: &[u8] = include_bytes!("../../tests/fixtures/source-plan/root.nar");
    const BASE: &str = "/nix/store/00000000000000000000000000000000-plan-demo-base";
    const HELPER: &str = "/nix/store/11111111111111111111111111111111-plan-demo-helper";
    const ROOT: &str = "/nix/store/44444444444444444444444444444444-plan-demo-demo";
    const UNSEEN: &str = "/nix/store/55555555555555555555555555555555-plan-demo-unseen";

    #[test]
    fn rejects_authenticated_malformed_nar_and_inexact_references() {
        let expected = BTreeSet::from([BASE, HELPER, ROOT]);
        let verify = |bytes: &[u8], refs: &BTreeSet<&str>| {
            verify_bytes(
                bytes,
                bytes.len() as u64,
                &sodium::sha256_nix32(bytes).unwrap(),
                refs,
            )
        };
        assert!(verify(CAPTURE, &expected).is_ok());

        let mut malformed = CAPTURE.to_vec();
        malformed[23] = 1;
        assert!(verify(&malformed, &expected)
            .unwrap_err()
            .contains("nonzero NAR padding"));

        let mut missing = expected.clone();
        missing.insert(UNSEEN);
        assert!(verify(CAPTURE, &missing)
            .unwrap_err()
            .contains("missing output store reference"));
        let mut wrong = expected;
        wrong.remove(HELPER);
        assert!(verify(CAPTURE, &wrong)
            .unwrap_err()
            .contains("unexpected output store reference"));
    }

    #[test]
    fn rejects_noncanonical_paths_and_disambiguates_absolute_tokens() {
        let sample = format!("#!{BASE}/bin/busybox sh\npaths={ROOT}:{HELPER}/bin/example\0");
        let mut paths = Vec::new();
        scan_contents(sample.as_bytes(), &mut |path| {
            paths.push(store_path(path)?.to_owned());
            Ok(())
        })
        .unwrap();
        assert_eq!(paths, [BASE, ROOT, HELPER]);

        for bad in [
            format!("{BASE}/../other"),
            format!("prefix{BASE}"),
            BASE.replacen("/nix/", "/nix//", 1),
            BASE.replacen("/nix/", "/nix/./", 1),
            "/nix/store/incomplete".into(),
        ] {
            assert!(
                scan_contents(bad.as_bytes(), &mut |path| store_path(path).map(|_| ())).is_err(),
                "{bad}"
            );
        }
    }
}
