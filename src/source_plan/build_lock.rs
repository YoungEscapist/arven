//! A reproducible selection from two authenticated inputs. The lock is
//! never an authority: regenerate it in full before comparing any bytes.
use super::{lock, recipe, sodium, Authenticated, Recipe};
use std::collections::BTreeMap;
use std::fmt::Write as _;

// Node subrecords stay scoped to the most recent node, so each signed
// input line contributes at most one line without repeating long IDs.
const MAX_BYTES: usize = recipe::MAX_BYTES * 2;

pub(super) fn render(
    recipe: &Recipe<'_>,
    signed: &Authenticated<'_>,
    selection: &lock::Selection<'_>,
    binary: Option<&str>,
    flags: &BTreeMap<&str, bool>,
) -> Result<String, String> {
    let mut text = format!(
        "nit-build-lock-v1\t{}\t{}\t{}\t{}\t{}\t{}\n",
        recipe.revision,
        recipe.index_hash,
        sodium::sha256_nix32(signed.recipe)?,
        recipe.build_system,
        recipe.system,
        recipe.package,
    );
    writeln!(
        text,
        "keys\t{}\t{}",
        sodium::sha256_nix32(&signed.index_key)?,
        sodium::sha256_nix32(&signed.recipe_key)?,
    )
    .unwrap();
    // The presence of an explicitly requested default must not change the
    // identity. Use the same complete flag set as the dependency planner.
    for (name, value) in flags {
        writeln!(text, "flag\t{name}\t{}", u8::from(*value)).unwrap();
    }
    let (attr, root) = recipe.selected(flags);
    writeln!(text, "root\t{attr}\t{root}").unwrap();
    for (&flag, extra) in &recipe.components {
        if flags[flag] {
            writeln!(text, "root\t{}\t{}", extra.package, extra.root).unwrap();
        }
    }
    if let Some(name) = binary {
        writeln!(text, "binary\t{name}").unwrap();
    }
    writeln!(
        text,
        "selection\t{}",
        sodium::sha256_nix32(selection.lock.as_bytes())?,
    )
    .unwrap();
    for row in selection.lock.lines().skip(1) {
        writeln!(text, "package\t{row}").unwrap();
    }

    // Traverse every selected dependency, including build tools hidden by
    // a locally cached root. Only the ordinary plan probes the input cache.
    for id in recipe.order(Some(flags))? {
        let node = &recipe.nodes[id];
        writeln!(
            text,
            "node\t{id}\t{}\t{}\t{}",
            node.output, node.digest, node.size,
        )
        .unwrap();
        if let Some((owner, path)) = node.builder {
            writeln!(text, "builder\t{owner}\t{path}").unwrap();
        }
        for (&dependency, &when) in &node.deps {
            if when.matches(flags) {
                writeln!(text, "dep\t{dependency}").unwrap();
            }
        }
        for reference in &node.refs {
            writeln!(text, "ref\t{reference}").unwrap();
        }
        for (kind, blobs) in [("source", &node.sources), ("patch", &node.patches)] {
            for digest in blobs {
                writeln!(text, "{kind}\t{digest}").unwrap();
            }
        }
        for &(when, arg) in &node.args {
            if when.matches(flags) {
                writeln!(text, "arg\t{arg}").unwrap();
            }
        }
        for (key, value) in &node.env {
            writeln!(text, "env\t{key}\t{value}").unwrap();
        }
    }
    if text.len() > MAX_BYTES {
        return Err("build lock size limit exceeded".into());
    }
    Ok(text)
}

pub(super) fn require(path: &str, expected: &str) -> Result<(), String> {
    let actual = super::file_bytes(path, "build lock", MAX_BYTES)?;
    if actual != expected.as_bytes() {
        return Err("build lock mismatch: check the signed inputs, selection and flags".into());
    }
    Ok(())
}
