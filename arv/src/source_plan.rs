//! Authenticate an offline source recipe and report a plan. The planner
//! never invokes a builder or changes the package store, cache or profile.
mod build_lock;
#[cfg(feature = "source-image")]
pub(crate) mod image;
mod options;
mod output;
mod recipe;
#[cfg(feature = "source-image")]
mod stage;

use crate::{archive, catalog, lock, sodium};
use recipe::Recipe;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write as _;
use std::io::{self, ErrorKind, Read, Write};
use std::path::Path;

const USAGE: &str = "usage: nit source-plan --index FILE --index-key FILE --index-signature FILE --recipe FILE --recipe-key FILE --recipe-signature FILE --inputs DIR (--nith-stdin [--print-lock] | --build-system SYSTEM --system SYSTEM --package NAME [--flag NAME=0|1 ...] [--component-output FLAG] [--verify-output | --pack-output DIR]) [--print-build-lock | --require-build-lock FILE] [--print-inputs] [--binary NAME]";
const STAGE_USAGE: &str = if cfg!(feature = "source-image") {
    " [--stage-input NODE DIR | --stage-build NODE DIR]"
} else {
    ""
};
const OPTIONS: &[&str] = &[
    "--index",
    "--index-key",
    "--index-signature",
    "--recipe",
    "--recipe-key",
    "--recipe-signature",
    "--build-system",
    "--system",
    "--package",
    "--inputs",
];
const MAX_INPUTS: u64 = 128 << 20;

fn bytes(path: &str, max: usize) -> Result<Vec<u8>, String> {
    file_bytes(path, "signed input", max)
}

fn file_bytes(path: impl AsRef<Path>, kind: &str, max: usize) -> Result<Vec<u8>, String> {
    let path = path.as_ref();
    let (file, len) = archive::input(path, kind, max as u64)?;
    let path = path.display();
    let mut data = Vec::with_capacity(len as usize);
    file.take(max as u64 + 1)
        .read_to_end(&mut data)
        .map_err(|e| format!("{path}: {e}"))?;
    if data.len() as u64 != len {
        return Err(format!("input length changed: {path}"));
    }
    Ok(data)
}

fn fixed<const N: usize>(path: &str) -> Result<[u8; N], String> {
    bytes(path, N)?
        .try_into()
        .map_err(|_| format!("expected {N} bytes in {path}"))
}

struct Inputs<'a> {
    directory: &'a Path,
    checked: BTreeMap<String, Option<u64>>,
    remaining: u64,
    missing: Option<String>,
}

impl<'a> Inputs<'a> {
    fn new(directory: &'a Path) -> Result<Self, String> {
        let stat = directory
            .symlink_metadata()
            .map_err(|e| format!("{}: {e}", directory.display()))?;
        if !stat.is_dir() {
            return Err(format!(
                "expected inputs directory: {}",
                directory.display()
            ));
        }
        Ok(Self {
            directory,
            checked: BTreeMap::new(),
            remaining: MAX_INPUTS,
            missing: None,
        })
    }

    // Only the dependencies actually visited by describe() belong in an
    // offline transfer. A missing buildable NAR is not a missing input.
    fn require_complete(&self) -> Result<(), String> {
        if let Some(first) = &self.missing {
            return Err(format!("incomplete offline inputs: {first}"));
        }
        Ok(())
    }

    fn inventory(&self, lock: &str) -> Result<String, String> {
        self.require_complete()?;
        let count = self.checked.values().flatten().count();
        let mut out = format!(
            "nit-source-inputs-v1\t{}\t{count}\t{}\n",
            sodium::sha256_nix32(lock.as_bytes())?,
            MAX_INPUTS - self.remaining,
        );
        for (name, size) in &self.checked {
            if let Some(size) = size {
                writeln!(out, "file\t{name}\t{size}").unwrap();
            }
        }
        Ok(out)
    }

    fn check(&mut self, digest: &str, nar_size: Option<u64>) -> Result<bool, String> {
        // Recipe parsing validated the Nix32 digest. It forms a single file name.
        let name = &digest["sha256:".len()..];
        let name = if nar_size.is_some() {
            format!("{name}.nar")
        } else {
            name.into()
        };
        let path = self.directory.join(&name);
        let len = if let Some(len) = self.checked.get(&name) {
            *len
        } else {
            let present = match path.symlink_metadata() {
                Ok(_) => true,
                Err(e) if e.kind() == ErrorKind::NotFound => false,
                Err(e) => return Err(format!("cannot inspect {}: {e}", path.display())),
            };
            let len = if present {
                Some(self.verify(&path, digest, nar_size)?)
            } else {
                None
            };
            self.checked.insert(name, len);
            len
        };
        if let (Some(expected), Some(actual)) = (nar_size, len) {
            if actual != expected {
                return Err(format!("NAR size mismatch: {}", path.display()));
            }
        }
        Ok(len.is_some())
    }

    fn verify(&mut self, path: &Path, digest: &str, size: Option<u64>) -> Result<u64, String> {
        let (file, len) = archive::input(path, "recipe input", recipe::MAX_FILE)?;
        if size.is_some_and(|expected| expected != len) {
            return Err(format!("NAR size mismatch: {}", path.display()));
        }
        self.remaining = self
            .remaining
            .checked_sub(len)
            .ok_or("recipe input byte limit exceeded")?;
        let mut input = file.take(len + 1);
        let mut hash = sodium::Sha256::new()?;
        let mut buf = [0; 8192];
        let mut read = 0;
        loop {
            let count = input
                .read(&mut buf)
                .map_err(|e| format!("{}: {e}", path.display()))?;
            if count == 0 {
                break;
            }
            read += count as u64;
            hash.update(&buf[..count])?;
        }
        if read != len || hash.finish()? != digest {
            return Err(format!(
                "recipe input hash or length mismatch: {}",
                path.display()
            ));
        }
        Ok(len)
    }
}

type CachedNodes<'a> = BTreeMap<&'a str, bool>;

fn describe<'a>(
    recipe: &Recipe<'a>,
    recipe_hash: &str,
    flags: &BTreeMap<&str, bool>,
    overrides: &BTreeMap<&str, bool>,
    inputs: &mut Inputs<'_>,
) -> Result<(String, CachedNodes<'a>), String> {
    let order = recipe.order(Some(flags))?;
    let mut needed: BTreeSet<_> = recipe.roots(Some(flags)).into_iter().collect();
    let mut cached = BTreeMap::new();
    for &id in order.iter().rev() {
        if !needed.contains(id) {
            continue;
        }
        let node = &recipe.nodes[id];
        let available = inputs.check(node.digest, Some(node.size))?;
        cached.insert(id, available);
        if !available {
            needed.extend(
                node.deps
                    .iter()
                    .filter(|(_, when)| when.matches(flags))
                    .map(|(&id, _)| id),
            );
        }
    }

    let mut out = format!(
        "nit-source-plan-v1\t{}\t{}\t{}\t{}\t{}\t{}\n",
        recipe.revision,
        recipe.index_hash,
        recipe_hash,
        recipe.build_system,
        recipe.system,
        recipe.package,
    );
    for (&name, &state) in flags {
        let choice = if overrides.contains_key(name) {
            "requested"
        } else {
            "default"
        };
        writeln!(
            out,
            "flag\t{name}\t{}\t{choice}\t{}",
            u8::from(state),
            recipe.flags[name].1
        )
        .unwrap();
    }
    if let Some(variant) = recipe.variant {
        let (package, root) = recipe.selected(flags);
        writeln!(out, "variant\t{}\t{package}\t{root}", variant.flag).unwrap();
    }
    for (&flag, extra) in &recipe.components {
        writeln!(
            out,
            "component\t{flag}\t{}\t{}\t{}",
            extra.package,
            extra.root,
            u8::from(flags[flag])
        )
        .unwrap();
    }
    for &(flag, required) in &recipe.requires {
        writeln!(out, "requires\t{flag}\t{required}").unwrap();
    }
    for id in order.into_iter().filter(|id| needed.contains(id)) {
        let node = &recipe.nodes[id];
        let status = match (cached[id], node.builder) {
            (true, _) => "cached-nar",
            (false, Some(_)) => "plan-build",
            (false, None) => {
                inputs
                    .missing
                    .get_or_insert_with(|| format!("cached NAR for {id}"));
                "missing-cache"
            }
        };
        writeln!(
            out,
            "node\t{id}\t{status}\t{}\t{}\t{}",
            node.output, node.digest, node.size
        )
        .unwrap();
        for reference in &node.refs {
            writeln!(out, "ref\t{id}\t{reference}").unwrap();
        }
        if cached[id] {
            continue;
        }
        for (&dependency, &when) in &node.deps {
            if when.matches(flags) {
                writeln!(out, "dep\t{id}\t{dependency}").unwrap();
            }
        }
        let Some((owner, path)) = node.builder else {
            continue;
        };
        writeln!(out, "builder\t{id}\t{}/{path}", recipe.nodes[owner].output).unwrap();
        for (kind, list) in [("source", &node.sources), ("patch", &node.patches)] {
            for &hash in list {
                let ready = if inputs.check(hash, None)? {
                    "verified"
                } else {
                    inputs
                        .missing
                        .get_or_insert_with(|| format!("{kind} for {id}"));
                    "missing"
                };
                writeln!(out, "{kind}\t{id}\t{ready}\t{hash}").unwrap();
            }
        }
        for &(when, arg) in &node.args {
            if when.matches(flags) {
                writeln!(out, "arg\t{id}\t{arg}").unwrap();
            }
        }
        for (&key, &value) in &node.env {
            writeln!(out, "env\t{id}\t{key}\t{value}").unwrap();
        }
    }
    Ok((out, cached))
}

struct Authenticated<'a> {
    recipe: &'a [u8],
    index_key: [u8; 32],
    recipe_key: [u8; 32],
}

fn with_recipe<T>(
    options: &BTreeMap<&str, &str>,
    binary: Option<&str>,
    requested: Option<&BTreeMap<&str, bool>>,
    consume: impl FnOnce(&Recipe<'_>, &Authenticated<'_>, &lock::Selection<'_>) -> Result<T, String>,
) -> Result<T, String> {
    let signed = bytes(options["--recipe"], recipe::MAX_BYTES)?;
    let recipe_key = fixed(options["--recipe-key"])?;
    sodium::verify(&recipe_key, &fixed(options["--recipe-signature"])?, &signed)
        .map_err(|e| format!("recipe: {e}"))?;
    let recipe = Recipe::parse(std::str::from_utf8(&signed).map_err(|_| "non-UTF8 recipe")?)?;
    if recipe.system != options["--system"] || recipe.build_system != options["--build-system"] {
        return Err("recipe platform mismatch".into());
    }
    if recipe.package != options["--package"] {
        return Err("recipe package mismatch".into());
    }

    let index = bytes(options["--index"], catalog::MAX_BYTES)?;
    let index_key = fixed(options["--index-key"])?;
    let catalog =
        lock::verified_catalog(&index, &index_key, &fixed(options["--index-signature"])?)?;
    let index_hash = sodium::sha256_nix32(&index)?;
    if recipe.index_hash != index_hash || recipe.revision != catalog.revision {
        return Err("recipe does not match signed index".into());
    }
    let selected = select_outputs(&recipe, catalog, &index_hash, binary, requested)?;
    let proof = Authenticated {
        recipe: &signed,
        index_key,
        recipe_key,
    };
    consume(&recipe, &proof, &selected)
}

fn select_outputs<'a>(
    recipe: &Recipe<'_>,
    catalog: catalog::Catalog<'a>,
    index_hash: &str,
    binary: Option<&str>,
    requested: Option<&BTreeMap<&str, bool>>,
) -> Result<lock::Selection<'a>, String> {
    if !catalog.rows.iter().any(|row| {
        row.system == recipe.system
            && row.attr == recipe.package
            && row.path == recipe.nodes[recipe.root].output
    }) {
        return Err("recipe root does not match signed index selection".into());
    }

    let mut names = vec![recipe.package.into()];
    if let Some(v) = recipe.variant {
        // Even a disabled alternative must be bound to the signed index.
        if !catalog.rows.iter().any(|row| {
            row.system == recipe.system
                && row.attr == v.package
                && row.path == recipe.nodes[v.root].output
        }) {
            return Err("variant does not match signed index selection".into());
        }
        if binary.is_some_and(|name| name == recipe.package || name == v.package) {
            return Err("binary selection cannot name a source variant".into());
        }
        match requested {
            None => names.push(v.package.into()),
            Some(flags) => names[0] = recipe.selected(flags).0.into(),
        }
    }
    for (&flag, extra) in &recipe.components {
        if !catalog.rows.iter().any(|row| {
            row.system == recipe.system
                && row.attr == extra.package
                && row.path == recipe.nodes[extra.root].output
        }) {
            return Err("component does not match signed index selection".into());
        }
        // None is used exclusively when installing or inspecting the whole
        // private image. A plan includes only explicitly enabled components.
        if requested.is_none_or(|flags| flags.get(flag) == Some(&true)) {
            names.push(extra.package.into());
        }
    }
    if let Some(binary) = binary {
        if recipe.components.values().any(|c| c.package == binary) {
            return Err("binary selection cannot name a source component".into());
        }
        // A second attribute may refer to exactly the same store object.
        // It must not re-enable a disabled component via the binary channel.
        if binary != recipe.package
            && catalog.rows.iter().any(|row| {
                row.system == recipe.system
                    && row.attr == binary
                    && recipe.nodes.values().any(|node| row.path == node.output)
            })
        {
            return Err("binary selection aliases a source output".into());
        }
        names.push(binary.to_owned());
    }
    lock::select_catalog(catalog, index_hash, recipe.system, &names)
}

pub(crate) fn run(args: &[String]) -> Result<(), String> {
    if args == ["--help"] {
        return writeln!(io::stdout().lock(), "{}{STAGE_USAGE}", crate::usage(USAGE))
            .map_err(|e| e.to_string());
    }
    let mut options = BTreeMap::new();
    let mut overrides = BTreeMap::new();
    let mut nith_stdin = false;
    let mut print_lock = false;
    let mut print_build = false;
    let mut print_inputs = false;
    let mut require_build = None;
    let mut component = None;
    let mut binary = None;
    let mut verify_output = false;
    let mut pack_output = None;
    let mut stage = None;
    let mut params = args.iter().map(String::as_str);
    while let Some(opt) = params.next() {
        if opt == "--print-inputs" {
            if print_inputs {
                return Err("repeated option --print-inputs".into());
            }
            print_inputs = true;
            continue;
        }
        if opt == "--print-build-lock" {
            if print_build {
                return Err("repeated option --print-build-lock".into());
            }
            print_build = true;
            continue;
        }
        if opt == "--print-lock" {
            if print_lock {
                return Err("repeated option --print-lock".into());
            }
            print_lock = true;
            continue;
        }
        if opt == "--nith-stdin" {
            if nith_stdin {
                return Err("repeated option --nith-stdin".into());
            }
            nith_stdin = true;
            continue;
        }
        if opt == "--verify-output" {
            if verify_output {
                return Err("repeated option --verify-output".into());
            }
            verify_output = true;
            continue;
        }
        let value = params.next().ok_or(USAGE)?;
        if opt == "--flag" {
            let Some((name, state @ ("0" | "1"))) = value.split_once('=') else {
                return Err("expected --flag NAME=0|1".into());
            };
            if overrides.insert(name, state == "1").is_some() {
                return Err(format!("repeated flag {name}"));
            }
        } else if value.is_empty() || value.starts_with("--") {
            return Err(USAGE.into());
        } else if opt == "--require-build-lock" {
            if require_build.replace(value).is_some() {
                return Err("repeated option --require-build-lock".into());
            }
        } else if opt == "--component-output" {
            if component.replace(value).is_some() {
                return Err("repeated option --component-output".into());
            }
        } else if opt == "--binary" {
            if binary.replace(value).is_some() {
                return Err("repeated option --binary".into());
            }
        } else if opt == "--pack-output" {
            if pack_output.replace(value).is_some() {
                return Err("repeated option --pack-output".into());
            }
        } else if matches!(opt, "--stage-input" | "--stage-build") && cfg!(feature = "source-image")
        {
            let dest = params
                .next()
                .filter(|value| !value.is_empty() && !value.starts_with("--"))
                .ok_or_else(|| format!("expected {opt} NODE DIR"))?;
            if let Some((previous, _, _)) = stage.replace((opt, value, dest)) {
                if previous == opt {
                    return Err(format!("repeated option {opt}"));
                }
                return Err("--stage-input and --stage-build cannot be combined".into());
            }
        } else if !OPTIONS.contains(&opt) {
            return Err(USAGE.into());
        } else if options.insert(opt, value).is_some() {
            return Err(format!("repeated option {opt}"));
        }
    }
    if let Some((mode, _, _)) = stage {
        if print_inputs
            || print_build
            || print_lock
            || verify_output
            || pack_output.is_some()
            || component.is_some()
        {
            return Err(format!("{mode} cannot be combined with other output modes"));
        }
        if require_build.is_none() {
            return Err(format!("{mode} requires --require-build-lock FILE"));
        }
    }
    if verify_output && pack_output.is_some() {
        return Err("--verify-output and --pack-output cannot be combined".into());
    }
    if print_inputs
        && (print_build
            || print_lock
            || verify_output
            || pack_output.is_some()
            || component.is_some())
    {
        return Err("--print-inputs cannot be combined with other output modes".into());
    }
    if print_build
        && (require_build.is_some() || print_lock || verify_output || pack_output.is_some())
    {
        return Err("--print-build-lock cannot be combined with other output or lock modes".into());
    }
    if (print_lock && !nith_stdin)
        || (binary.is_some()
            && !print_lock
            && !print_build
            && !print_inputs
            && require_build.is_none())
    {
        return Err(
            "lock selection requires --nith-stdin --print-lock or a build lock mode".into(),
        );
    }
    if component.is_some() && !(verify_output || pack_output.is_some()) {
        return Err("--component-output requires output verification or packing".into());
    }
    if component.is_some() && !overrides.is_empty() && require_build.is_none() {
        return Err("--component-output cannot be combined with --flag".into());
    }
    let request;
    if nith_stdin {
        let identity = ["--package", "--build-system", "--system"];
        if identity.iter().any(|key| options.contains_key(key))
            || !overrides.is_empty()
            || verify_output
            || pack_output.is_some()
        {
            return Err(
                "--nith-stdin is for planning only and replaces package, platforms and flags"
                    .into(),
            );
        }
        if options.len() != OPTIONS.len() - identity.len() {
            return Err(USAGE.into());
        }
        request = options::read(io::stdin().lock())?;
        let selection = options::parse(&request)?;
        options.insert("--package", selection.package);
        options.insert("--build-system", selection.build);
        options.insert("--system", selection.system);
        overrides = selection.flags;
    } else if options.len() != OPTIONS.len() {
        return Err(USAGE.into());
    }

    with_recipe(
        &options,
        binary,
        Some(&overrides),
        |recipe, signed, selection| {
            let mut flags = recipe.defaults();
            for (&flag, &state) in &overrides {
                *flags
                    .get_mut(flag)
                    .ok_or_else(|| format!("unknown flag {flag}"))? = state;
            }
            recipe.check_flags(&flags)?;
            let directory = Path::new(options["--inputs"]);
            let mut inputs = Inputs::new(directory)?;
            let mut inventory_lock = None;
            if print_build || print_inputs || require_build.is_some() {
                let text = build_lock::render(recipe, signed, selection, binary, &flags)?;
                if let Some(path) = require_build {
                    build_lock::require(path, &text)?;
                }
                if print_build {
                    let mut out = io::stdout().lock();
                    return out
                        .write_all(text.as_bytes())
                        .and_then(|_| out.flush())
                        .map_err(|e| e.to_string());
                }
                if print_inputs || stage.is_some() {
                    inventory_lock = Some(text);
                }
            }
            if print_lock {
                if recipe.components.is_empty() && recipe.variant.is_none() {
                    return Err(
                        "a variant or component recipe is required to print a Nith selection lock"
                            .into(),
                    );
                }
                return io::stdout()
                    .lock()
                    .write_all(selection.lock.as_bytes())
                    .map_err(|e| e.to_string());
            }
            let output = match component {
                Some(name) => {
                    let extra = recipe
                        .components
                        .get(name)
                        .ok_or("unknown output component")?;
                    if require_build.is_some() && !flags[name] {
                        return Err("component disabled in build lock".into());
                    }
                    extra.root
                }
                None => recipe.selected(&flags).1,
            };
            if let Some(tree) = pack_output {
                let nar = output::pack(&recipe.nodes[output], Path::new(tree))?;
                let mut stdout = io::stdout().lock();
                return stdout
                    .write_all(&nar)
                    .and_then(|_| stdout.flush())
                    .map_err(|e| e.to_string());
            }
            let report = if verify_output {
                output::verify(recipe, output, directory)?
            } else {
                let (plan, _cached) = describe(
                    recipe,
                    &sodium::sha256_nix32(signed.recipe)?,
                    &flags,
                    &overrides,
                    &mut inputs,
                )?;
                if let Some(lock) = inventory_lock {
                    #[cfg(feature = "source-image")]
                    if let Some((mode, id, dest)) = stage {
                        if mode == "--stage-build" {
                            return stage::build(
                                recipe,
                                id,
                                &flags,
                                &_cached,
                                &inputs,
                                Path::new(dest),
                            );
                        }
                        inputs.require_complete()?;
                        let cached = _cached.get(id).ok_or_else(|| {
                            format!("source input node {id} is not reached by the plan")
                        })?;
                        if !cached {
                            return Err(format!("source input {id} has no cached NAR"));
                        }
                        return stage::extract(&recipe.nodes[id], directory, Path::new(dest));
                    }
                    inputs.inventory(&lock)?
                } else {
                    plan
                }
            };
            let mut out = io::stdout().lock();
            out.write_all(report.as_bytes())
                .and_then(|_| out.flush())
                .map_err(|e| e.to_string())
        },
    )
}
