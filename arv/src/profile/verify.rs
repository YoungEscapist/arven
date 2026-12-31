//! Verify an installed image against an independently supplied signed catalogue.
//! Never trust image-local digests as proof of the dependency graph.
use super::{
    active, directory_chain, generations, invalid, lock_image, origin, read, regular, store, Image,
    MAX_IMAGE_INFO,
};
use crate::{catalog, lock, narinfo, read_limited};
use std::io::{self, Write};
use std::path::Path;

pub(crate) fn run(root: &Path, system: &str, metadata: &Path, config: &Path) -> io::Result<()> {
    let _guard = lock_image(root)?;
    let ids = generations(root)?;
    let current = active(root)?;
    if !ids.contains(&1) || !ids.contains(&current) {
        return Err(invalid("missing active or initial generation"));
    }
    directory_chain(config)?;
    directory_chain(metadata)?;
    for name in ["index.tsv", "index.pub", "index.sig"] {
        regular(&config.join(name))?;
    }
    let bytes =
        read_limited(&config.join("index.tsv"), catalog::MAX_BYTES).map_err(io::Error::other)?;
    let key = lock::read(&config.join("index.pub")).map_err(io::Error::other)?;
    let sig = lock::read(&config.join("index.sig")).map_err(io::Error::other)?;
    let marker = read(&root.join(".nit-image"), MAX_IMAGE_INFO)?;
    let initial = origin(root, &marker)?;
    let image = Image::parse(root, &initial, &marker)?;
    let names = image
        .packages
        .keys()
        .map(|name| name.to_string())
        .collect::<Vec<_>>();
    let selected = lock::select(&bytes, &key, &sig, system, &names).map_err(io::Error::other)?;
    if selected.lock != initial
        || read(&root.join("profiles/1/nit.lock"), catalog::MAX_BYTES)? != initial
    {
        return Err(invalid("initial lock does not match verified selection"));
    }

    // Only the verified initial rows may be selected by later generations.
    // Bind every edge to signed narinfo, including self-references and edges
    // whose removal would not change the set of reachable store paths.
    let all = narinfo::closure(&selected.roots, metadata).map_err(io::Error::other)?;
    if image.graph.len() != all.len()
        || image.graph.iter().any(|(path, (ty, refs))| {
            *ty != "dir" || all.get(*path).is_none_or(|item| item.references != *refs)
        })
    {
        return Err(invalid("image graph does not match signed closure"));
    }
    // load reconstructs the exact active lock and paths from those verified
    // rows and edges, then compares every bin link without dereferencing it.
    let (parent, installed) = image.load(current)?;
    if parent != 0 && !ids.contains(&parent) {
        return Err(invalid("missing parent generation"));
    }
    store::verify_profile(root, &installed, &all)?;
    if active(root)? != current {
        return Err(invalid("active profile changed"));
    }
    writeln!(
        io::stdout().lock(),
        "generation {current} verified, {} store paths",
        installed.paths.lines().count()
    )
}
