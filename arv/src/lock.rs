use crate::{catalog, sodium};
use std::collections::BTreeSet;
use std::path::Path;

pub struct Selection<'a> {
    pub lock: String,
    pub roots: Vec<&'a str>,
}

pub fn verified_catalog<'a>(
    input: &'a [u8],
    key: &[u8; 32],
    signature: &[u8; 64],
) -> Result<catalog::Catalog<'a>, String> {
    sodium::verify(key, signature, input).map_err(|e| format!("index: {e}"))?;
    catalog::parse(std::str::from_utf8(input).map_err(|_| "non-UTF8 index")?)
}

pub fn select<'a>(
    input: &'a [u8],
    key: &[u8; 32],
    signature: &[u8; 64],
    system: &str,
    names: &[String],
) -> Result<Selection<'a>, String> {
    // A profile may be empty after the last removal. The lock, closure
    // and install commands still require at least one explicit name.
    if !catalog::supported(system) {
        return Err("expected supported system".into());
    }
    let index = verified_catalog(input, key, signature)?;
    let hash = sodium::sha256_nix32(input)?;
    select_catalog(index, &hash, system, names)
}

pub(crate) fn select_catalog<'a>(
    index: catalog::Catalog<'a>,
    hash: &str,
    system: &str,
    names: &[String],
) -> Result<Selection<'a>, String> {
    let selected: BTreeSet<_> = names.iter().map(String::as_str).collect();
    if selected.len() != names.len() {
        return Err("duplicate package selection".into());
    }

    let mut lock = format!(
        "nit-lock-v1\tnit-index-v1\t{}\t{system}\t{hash}\t{}\n",
        index.revision,
        selected.len()
    );
    let mut roots = vec![];
    for p in index.rows {
        if p.system == system && selected.contains(p.attr) {
            lock.push_str(&format!("{}\t{}\t{}\n", p.attr, p.version, p.path));
            roots.push(p.path);
        }
    }
    if roots.len() != selected.len() {
        return Err("package absent on selected platform".into());
    }
    Ok(Selection { lock, roots })
}

pub fn read<const N: usize>(path: &Path) -> Result<[u8; N], String> {
    crate::read_limited(path, N)?
        .try_into()
        .map_err(|_| format!("expected {N} bytes in {}", path.display()))
}

#[cfg(test)]
mod tests {
    use super::*;
    const KEY: &[u8; 32] = include_bytes!("../tests/fixtures/demo.pub");
    const SIG: &[u8; 64] = include_bytes!("../tests/fixtures/demo.sig");
    const INDEX: &[u8] = include_bytes!("../catalog/small.tsv");

    #[test]
    fn verifies_complete_input_and_trusted_key() {
        let names = ["ripgrep".into()];
        let verify = |data: &[u8], key, sig| select(data, key, sig, "x86_64-linux", &names).is_ok();
        assert!(verify(INDEX, KEY, SIG));
        // Change just the commit while preserving the syntax.
        let mut changed = INDEX.to_vec();
        changed["nit-index-v1\t".len()] = b'f';
        assert!(!verify(&changed, KEY, SIG));
        assert!(!verify(&INDEX[..INDEX.len() - 1], KEY, SIG));
        let mut sig = *SIG;
        sig[63] ^= 1;
        assert!(!verify(INDEX, KEY, &sig));
        assert!(!verify(INDEX, &[0; 32], SIG));
    }

    #[test]
    fn locks_are_reproducible_and_platform_specific() {
        let mut names = ["ripgrep".into(), "fd".into()];
        let x = select(INDEX, KEY, SIG, "x86_64-linux", &names).unwrap();
        assert!(x
            .lock
            .contains("sha256:0kkpsq249agsm7gm2nswkshx9rsg9c2059prp6jwpnz14pqdljip"));
        names.reverse();
        assert_eq!(
            x.lock,
            select(INDEX, KEY, SIG, "x86_64-linux", &names)
                .unwrap()
                .lock
        );
        let a = select(INDEX, KEY, SIG, "aarch64-linux", &names).unwrap();
        assert_ne!(x.roots, a.roots);
        assert!(select(INDEX, KEY, SIG, "x86_64-linux", &["fd".into(), "fd".into()]).is_err());
        assert!(select(INDEX, KEY, SIG, "x86_64-linux", &["missing".into()]).is_err());
    }
}
