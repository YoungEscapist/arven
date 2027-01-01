//! Build a private image from signed source outputs and an optional binary closure.
use super::{output, recipe::Node, with_recipe, MAX_INPUTS, OPTIONS};
use crate::{install, nar, narinfo, profile};
use std::collections::BTreeMap;
use std::fs;
use std::io::{self, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt};
use std::path::{Component, Path, PathBuf};

const ARGUMENTS: &str = "--root DIR --index FILE --index-key FILE --index-signature FILE --recipe FILE --recipe-key FILE --recipe-signature FILE --build-system SYSTEM --system SYSTEM --package NAME --inputs DIR [--binary NAME --cache DIRECTORY]";

unsafe extern "C" {
    fn getuid() -> u32;
    fn geteuid() -> u32;
}

fn invalid(message: impl Into<String>) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message.into())
}

fn private_root(root: &Path) -> io::Result<PathBuf> {
    // SAFETY: these libc functions take no arguments and cannot fail.
    let uid = unsafe { getuid() };
    if uid == 0 || uid != unsafe { geteuid() } {
        return Err(invalid("source images require an unprivileged user"));
    }
    let root = std::path::absolute(root)?.components().collect::<PathBuf>();
    let parent = root
        .parent()
        .ok_or_else(|| invalid("choose a private image directory"))?;
    if root.components().any(|c| c == Component::ParentDir)
        || [
            "/nix", "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/proc", "/sys", "/boot",
            "/run", "/root",
        ]
        .iter()
        .any(|base| root.starts_with(base))
        || (root.starts_with("/dev") && !root.starts_with("/dev/shm"))
    {
        return Err(invalid("choose an image directory outside system paths"));
    }
    profile::directory_chain(parent)?;
    let owner = parent.symlink_metadata()?;
    if owner.uid() != uid || owner.mode() & 0o077 != 0 {
        return Err(invalid(
            "image parent must be private and owned by the caller",
        ));
    }
    Ok(root)
}

type Runtime<'a> = BTreeMap<&'a str, &'a Node<'a>>;

fn runtime<'a>(recipe: &'a super::Recipe<'a>) -> Result<Runtime<'a>, String> {
    if !recipe.flags.is_empty() && recipe.components.is_empty() && recipe.variant.is_none() {
        return Err("source images require a recipe without flags or conditions".into());
    }
    let all: Runtime<'_> = recipe
        .nodes
        .values()
        .map(|node| (node.output, node))
        .collect();
    for (&path, node) in &all {
        for &reference in &node.refs {
            if !all.contains_key(reference) {
                return Err(format!(
                    "undeclared runtime reference {reference} from {path}"
                ));
            }
        }
    }

    let mut pending: Vec<_> = recipe
        .roots(None)
        .into_iter()
        .map(|id| recipe.nodes[id].output)
        .collect();
    let mut selected = BTreeMap::new();
    let mut total = 0;
    while let Some(path) = pending.pop() {
        let node = all[path];
        if selected.insert(path, node).is_none() {
            total += node.size;
            if total > MAX_INPUTS {
                return Err("source image exceeds 128 MiB runtime NAR budget".into());
            }
            pending.extend(node.refs.iter().copied());
        }
    }
    Ok(selected)
}

enum Object<'a> {
    Source(&'a Node<'a>, &'a Path),
    Binary {
        info: &'a narinfo::VerifiedNarInfo,
        cache: &'a Path,
        root: &'a str,
    },
}

impl<'a> Object<'a> {
    fn references(&self) -> Vec<&'a str> {
        match self {
            Self::Source(node, _) => node.refs.iter().copied().collect(),
            Self::Binary { info, .. } => info.references.iter().map(String::as_str).collect(),
        }
    }

    fn extract(&self, dest: &Path) -> io::Result<PathBuf> {
        match self {
            Self::Source(node, inputs) => {
                let bytes = output::read_nar(node, inputs)
                    .map_err(|e| invalid(format!("{}: {e}", node.output)))?;
                nar::extract(bytes.as_slice(), dest, node.size)
            }
            Self::Binary { info, cache, root } => {
                install::extract_archive(cache, info, dest, false)
                    .map_err(|e| invalid(narinfo::cache_error(&[root], &info.path, e)))
            }
        }
    }

    fn verify(&self, item: &Path) -> io::Result<()> {
        match self {
            Self::Source(node, _) => output::dump_nar(node, item).map(|_| ()).map_err(invalid),
            Self::Binary { info, .. } => profile::source::verify_binary(item, info),
        }
    }
}

type Graph<'a> = BTreeMap<&'a str, Object<'a>>;

fn add_binary<'a>(
    graph: &mut Graph<'a>,
    binary: &'a BTreeMap<String, narinfo::VerifiedNarInfo>,
    cache: &'a Path,
    root: &'a str,
) -> Result<(), String> {
    if graph.len() + binary.len() > narinfo::MAX_PATHS {
        return Err("mixed image exceeds closure path count limit".into());
    }
    let mut total: u64 = graph
        .values()
        .map(|object| match object {
            Object::Source(node, _) => node.size,
            Object::Binary { info, .. } => info.nar_size,
        })
        .sum();
    for (path, info) in binary {
        if graph.contains_key(path.as_str()) {
            return Err(format!("source and binary closures overlap at {path}"));
        }
        if info.nar_size > install::MAX_OBJECT as u64 || info.nar_size % 8 != 0 {
            return Err(format!("unsupported NAR size for {path}"));
        }
        total += info.nar_size;
        if total > install::MAX_IMAGE {
            return Err("mixed image exceeds 1 GiB prototype limit".into());
        }
        graph.insert(path, Object::Binary { info, cache, root });
    }
    Ok(())
}

fn create(root: &Path, lock: &str, nodes: &Graph<'_>, version: &str) -> io::Result<()> {
    match root.symlink_metadata() {
        Ok(_) => return Err(invalid("source image root must be new")),
        Err(e) if e.kind() == io::ErrorKind::NotFound => (),
        Err(e) => return Err(e),
    }
    let parent = root
        .parent()
        .ok_or_else(|| invalid("missing image parent"))?;
    let staging = parent.join(format!(".nit-source-image-{}", std::process::id()));
    fs::DirBuilder::new().mode(0o700).create(&staging)?;
    let result = (|| {
        fs::create_dir_all(staging.join("nix/store"))?;
        let temp = staging.join(".extract");
        for (&path, node) in nodes {
            let item = node.extract(&temp)?;
            fs::rename(item, install::store_item(&staging, path))?;
            fs::remove_dir(&temp)?;
        }
        profile::initialize_graph(
            &staging,
            lock,
            version,
            nodes.iter().map(|(&path, node)| (path, node.references())),
        )?;
        install::publish(&staging, root)
    })();
    if let Err(error) = result {
        if let Err(cleanup) = fs::remove_dir_all(&staging) {
            return Err(io::Error::other(format!(
                "{error}; cannot clean {}: {cleanup}",
                staging.display()
            )));
        }
        return Err(error);
    }
    Ok(())
}

pub(crate) fn run(command: &str, args: &[String]) -> Result<(), String> {
    let usage = || {
        let optional = if command == "source-image" {
            "[--empty] "
        } else {
            ""
        };
        let operation = if command == "source-profile" {
            " -- {plan LOCK|select LOCK|switch NUMBER|verify}"
        } else {
            ""
        };
        format!(
            "usage: {} {command} {optional}{ARGUMENTS}{operation}",
            crate::program()
        )
    };
    if args == ["--help"] {
        return writeln!(io::stdout().lock(), "{}", usage()).map_err(|e| e.to_string());
    }
    let empty = command == "source-image" && args.first().is_some_and(|arg| arg == "--empty");
    let [flag, root, tail @ ..] = &args[usize::from(empty)..] else {
        return Err(usage());
    };
    if flag != "--root" || root.is_empty() || root.starts_with("--") {
        return Err(usage());
    }
    let (tail, operation) = if command == "source-profile" {
        let separator = tail.iter().position(|arg| arg == "--").ok_or_else(usage)?;
        let operation = &tail[separator + 1..];
        match operation {
            [command] if command == "verify" => (),
            [command, arg]
                if matches!(command.as_str(), "plan" | "select" | "switch")
                    && !arg.is_empty()
                    && !arg.starts_with("--") =>
            {
                ()
            }
            _ => return Err(usage()),
        }
        (&tail[..separator], operation)
    } else {
        (tail, &[][..])
    };
    let mut options = BTreeMap::new();
    let mut pairs = tail.chunks_exact(2);
    for pair in &mut pairs {
        let opt = pair[0].as_str();
        let value = pair[1].as_str();
        if !(OPTIONS.contains(&opt) || matches!(opt, "--binary" | "--cache"))
            || value.is_empty()
            || value.starts_with("--")
        {
            return Err(usage());
        }
        if options.insert(opt, value).is_some() {
            return Err(format!("repeated option {opt}"));
        }
    }
    let binary = options.remove("--binary");
    let cache = options.remove("--cache").map(Path::new);
    if !pairs.remainder().is_empty()
        || options.len() != OPTIONS.len()
        || binary.is_some() != cache.is_some()
    {
        return Err(usage());
    }
    let root = private_root(Path::new(root)).map_err(|e| e.to_string())?;
    with_recipe(&options, binary, None, |recipe, _, selection| {
        if command == "source-image" && !recipe.components.is_empty() && !empty {
            return Err("component images must start with --empty".into());
        }
        if command == "source-image" && recipe.variant.is_some() && !empty {
            return Err("variant images must start with --empty".into());
        }
        let runtime = runtime(recipe)?;
        let inputs = Path::new(options["--inputs"]);
        profile::directory_chain(inputs).map_err(|e| e.to_string())?;
        let mut nodes: Graph<'_> = runtime
            .into_iter()
            .map(|(path, node)| (path, Object::Source(node, inputs)))
            .collect();
        let closure;
        let versions = if let Some(cache) = cache {
            let path = selection
                .roots
                .iter()
                .copied()
                .find(|path| !nodes.contains_key(path))
                .ok_or("source and binary roots overlap")?;
            let metadata = cache.join("metadata");
            profile::directory_chain(&metadata).map_err(|e| e.to_string())?;
            if command == "source-image" {
                profile::directory_chain(&cache.join("nar")).map_err(|e| e.to_string())?;
            }
            closure = narinfo::closure(&[path], &metadata)?;
            add_binary(&mut nodes, &closure, cache, path)?;
            [profile::source::MIXED, profile::source::MIXED_EMPTY]
        } else if !recipe.components.is_empty() {
            [profile::source::MIXED, profile::source::MIXED_EMPTY]
        } else {
            [profile::source::FULL, profile::source::EMPTY]
        };
        let lock = &selection.lock;
        if command == "source-image" {
            create(&root, lock, &nodes, versions[usize::from(empty)]).map_err(|e| e.to_string())?;
            writeln!(
                io::stdout().lock(),
                "installed {} store paths under {}",
                nodes.len(),
                root.display()
            )
        } else {
            profile::source::verified_operation(
                &root,
                lock,
                versions,
                nodes.iter().map(|(&path, node)| (path, node.references())),
                |path, item| nodes[path].verify(item),
                operation,
                recipe.variant.map(|v| [recipe.package, v.package]),
            )
        }
        .map_err(|e| e.to_string())
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::source_plan::Recipe;

    const RECIPE: &str = include_str!("../../tests/fixtures/source-plan/image-recipe.tsv");

    #[test]
    fn rejects_unknown_references_even_in_build_only_nodes() {
        let changed = RECIPE.replace(
            "\nnode\tdemo",
            "\nref\t/nix/store/55555555555555555555555555555555-plan-demo-unseen\nnode\tdemo",
        );
        let recipe = Recipe::parse(&changed).unwrap();
        assert!(runtime(&recipe)
            .err()
            .unwrap()
            .contains("undeclared runtime reference"));
    }

    #[test]
    fn rejects_binary_overlap_and_out_of_budget_metadata_before_extraction() {
        let recipe = Recipe::parse(RECIPE).unwrap();
        let cache = Path::new("unused");
        let binary_root = "/nix/store/y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p-ripgrep-15.2.0";
        let metadata = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/ripgrep");
        let mut binary = narinfo::closure(&[binary_root], &metadata).unwrap();
        let graph = || {
            runtime(&recipe)
                .unwrap()
                .into_iter()
                .map(|(path, node)| (path, Object::Source(node, cache)))
                .collect()
        };
        let mut combined = graph();
        add_binary(&mut combined, &binary, cache, binary_root).unwrap();
        assert_eq!(combined.len(), 3 + binary.len());

        // Exactly 1 GiB of binary NARs still exceeds the combined image budget.
        for info in binary.values_mut() {
            info.nar_size = install::MAX_OBJECT as u64;
        }
        assert_eq!(binary.len(), 8);
        assert!(add_binary(&mut graph(), &binary, cache, binary_root)
            .unwrap_err()
            .contains("image exceeds 1 GiB"));

        let mut info = binary.remove(binary_root).unwrap();
        info.nar_size += 8;
        assert!(add_binary(
            &mut graph(),
            &BTreeMap::from([(info.path.clone(), info)]),
            cache,
            binary_root,
        )
        .unwrap_err()
        .contains("unsupported NAR size"));

        let mut overlap = binary.into_values().next().unwrap();
        overlap.path = recipe.nodes[recipe.root].output.into();
        assert!(add_binary(
            &mut graph(),
            &BTreeMap::from([(overlap.path.clone(), overlap)]),
            cache,
            binary_root,
        )
        .unwrap_err()
        .contains("closures overlap"));
    }
}
