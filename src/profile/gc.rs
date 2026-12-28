//! Compute reachability only. An unregistered path can never enter this plan.
use super::{invalid, number, Image, USAGE};
use std::collections::BTreeSet;
use std::io;

pub(super) struct Plan<'a> {
    pub(super) keep: BTreeSet<&'a str>,
    pub(super) candidates: BTreeSet<&'a str>,
}

// The caller holds lock_root throughout the operation. Derive roots from each
// validated selection; never trust a list of paths on disk in isolation.
pub(super) fn plan<'a>(
    image: &Image<'a>,
    ids: &BTreeSet<u64>,
    current: u64,
    excluded: &BTreeSet<u64>,
    extra_roots: &[&str],
) -> io::Result<Plan<'a>> {
    if !ids.contains(&current) || !excluded.is_subset(ids) {
        return Err(invalid("unknown generation"));
    }
    if excluded.contains(&current) {
        return Err(invalid("cannot exclude the active generation"));
    }
    let mut roots = BTreeSet::new();
    for &id in ids {
        // Even excluded generations must be internally consistent.
        let (parent, selection) = image.load(id)?;
        if parent != 0 && !ids.contains(&parent) && !image.retired.contains(&parent) {
            return Err(invalid("missing parent generation"));
        }
        if id == 1 && selection.paths.lines().count() != image.graph.len() {
            return Err(invalid("unreachable entries in the initial graph"));
        }
        if !excluded.contains(&id) {
            roots.extend(selection.packages.values().copied());
        }
    }
    // Process roots must identify known items, including intermediate nodes.
    // Borrow only validated graph keys, never paths provided by the caller.
    for &root in extra_roots {
        let (&path, _) = image
            .graph
            .get_key_value(root)
            .ok_or(invalid("unregistered extra root"))?;
        roots.insert(path);
    }
    let keep = image.closure(roots.into_iter())?;
    let candidates = image
        .graph
        .keys()
        .copied()
        .filter(|&path| !keep.contains(path) && !image.collected.contains(path))
        .collect();
    Ok(Plan { keep, candidates })
}

pub(super) fn preview(
    image: &Image<'_>,
    ids: &BTreeSet<u64>,
    current: u64,
    args: &[String],
) -> io::Result<String> {
    let Some((flag, rest)) = args.split_first() else {
        return Err(invalid(USAGE));
    };
    if flag != "--dry-run" {
        return Err(invalid(USAGE));
    }
    let mut excluded = BTreeSet::new();
    for pair in rest.chunks(2) {
        match pair {
            [opt, id] if opt == "--exclude" => {
                if !excluded.insert(number(id)?) {
                    return Err(invalid("duplicate excluded generation"));
                }
            }
            _ => return Err(invalid(USAGE)),
        }
    }
    validate_history(image, ids)?;
    let Plan { keep, candidates } = plan(image, ids, current, &excluded, &[])?;
    let mut listing = String::new();
    for &path in keep.union(&candidates) {
        listing.push_str(if keep.contains(path) {
            "keep\t"
        } else {
            "candidate\t"
        });
        listing.push_str(path);
        listing.push('\n');
    }
    Ok(listing)
}

pub(super) fn validate_history(image: &Image<'_>, ids: &BTreeSet<u64>) -> io::Result<()> {
    // Reject gaps or evidence of an incomplete switch instead of guessing.
    if !ids.is_disjoint(&image.retired)
        || ids.last().max(image.retired.last()).copied()
            != Some((ids.len() + image.retired.len()) as u64)
    {
        return Err(invalid("incomplete generation history"));
    }
    for name in [".nit-switch", ".nit-profile"] {
        match image.root.join(name).symlink_metadata() {
            Err(e) if e.kind() == io::ErrorKind::NotFound => (),
            Err(e) => return Err(e),
            Ok(_) => return Err(invalid("unfinished profile switch")),
        }
    }
    Ok(())
}
