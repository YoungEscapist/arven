use crate::{catalog, narinfo};
use std::collections::{BTreeMap, BTreeSet};

pub(super) const MAX_BYTES: usize = 128 << 10;
pub(super) const MAX_FILE: u64 = 16 << 20;
const MAX_NODES: usize = 128;
pub(super) const MAX_FLAGS: usize = 16;

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) struct Condition<'a>(Option<(&'a str, bool)>);

impl Condition<'_> {
    pub(super) fn matches(self, flags: &BTreeMap<&str, bool>) -> bool {
        self.0.is_none_or(|(name, state)| flags[name] == state)
    }
}

pub(super) struct Recipe<'a> {
    pub revision: &'a str,
    pub index_hash: &'a str,
    pub build_system: &'a str,
    pub system: &'a str,
    pub package: &'a str,
    pub root: &'a str,
    pub flags: BTreeMap<&'a str, (bool, &'a str)>,
    pub requires: BTreeSet<(&'a str, &'a str)>,
    pub nodes: BTreeMap<&'a str, Node<'a>>,
}

pub(super) struct Node<'a> {
    pub output: &'a str,
    pub digest: &'a str,
    pub size: u64,
    pub builder: Option<(&'a str, &'a str)>,
    pub deps: BTreeMap<&'a str, Condition<'a>>,
    pub sources: Vec<&'a str>,
    pub patches: Vec<&'a str>,
    pub args: Vec<(Condition<'a>, &'a str)>,
    pub env: BTreeMap<&'a str, &'a str>,
    pub refs: BTreeSet<&'a str>,
}

fn name(field: &str) -> bool {
    catalog::token(field, b"_-")
}

fn file_name(field: &str) -> bool {
    catalog::token(field, b"._+-")
}

fn builder_path(path: &str) -> bool {
    path.starts_with("bin/") && path.split('/').all(file_name)
}

impl<'a> Recipe<'a> {
    pub(super) fn parse(text: &'a str) -> Result<Self, String> {
        if !text
            .bytes()
            .all(|b| matches!(b, b'\n' | b'\t' | b' '..=b'~'))
        {
            return Err("invalid recipe encoding".into());
        }
        let mut lines = text
            .strip_suffix('\n')
            .ok_or("missing recipe final LF")?
            .split('\n');
        let header: Vec<_> = lines.next().unwrap().split('\t').collect();
        let ["nit-source-v1", revision, index_hash, build_system, system, package, root] =
            header.as_slice()
        else {
            return Err("invalid or unsupported recipe header".into());
        };
        if !catalog::valid_revision(revision)
            || narinfo::digest(index_hash).is_err()
            || !catalog::supported(build_system)
            || !catalog::supported(system)
            || !name(package)
            || !name(root)
        {
            return Err("invalid recipe identity".into());
        }
        let mut recipe = Self {
            revision,
            index_hash,
            build_system,
            system,
            package,
            root,
            flags: BTreeMap::new(),
            requires: BTreeSet::new(),
            nodes: BTreeMap::new(),
        };
        let mut current = None;
        let mut paths = BTreeSet::new();
        for (i, line) in lines.enumerate() {
            let fields: Vec<_> = line.split('\t').collect();
            let error = || format!("invalid or repeated recipe record at line {}", i + 2);
            match fields.as_slice() {
                ["flag", flag, state @ ("0" | "1"), reason]
                    if current.is_none() && name(flag) && !reason.is_empty() =>
                {
                    if recipe.flags.len() == MAX_FLAGS
                        || recipe.flags.insert(flag, (*state == "1", reason)).is_some()
                    {
                        return Err(error());
                    }
                }
                ["requires", flag, required] if current.is_none() => {
                    if flag == required
                        || !recipe.flags.contains_key(flag)
                        || !recipe.flags.contains_key(required)
                        || !recipe.requires.insert((flag, required))
                    {
                        return Err(error());
                    }
                }
                ["node", id, output, digest, size, owner, path] if name(id) => {
                    let builder = match (*owner, *path) {
                        ("-", "-") => None,
                        (owner, path) if name(owner) && builder_path(path) => Some((owner, path)),
                        _ => return Err(error()),
                    };
                    let count = size.parse::<u64>().map_err(|_| error())?;
                    if !catalog::store_path(output)
                        || narinfo::digest(digest).is_err()
                        || !size.bytes().all(|b| b.is_ascii_digit())
                        || size.starts_with('0')
                        || count > MAX_FILE
                        || count % 8 != 0
                        || !paths.insert(*output)
                        || recipe.nodes.contains_key(id)
                        || recipe.nodes.len() == MAX_NODES
                    {
                        return Err(error());
                    }
                    recipe.nodes.insert(
                        id,
                        Node {
                            output,
                            digest,
                            size: count,
                            builder,
                            deps: BTreeMap::new(),
                            sources: Vec::new(),
                            patches: Vec::new(),
                            args: Vec::new(),
                            env: BTreeMap::new(),
                            refs: BTreeSet::new(),
                        },
                    );
                    current = Some(*id);
                }
                record => {
                    let id = current.ok_or_else(error)?;
                    let node = recipe.nodes.get_mut(id).unwrap();
                    let condition = |s: &'a str| {
                        if s == "-" {
                            return Ok(Condition(None));
                        }
                        let (flag, state) =
                            s.strip_prefix('!').map_or((s, true), |flag| (flag, false));
                        recipe
                            .flags
                            .contains_key(flag)
                            .then_some(Condition(Some((flag, state))))
                            .ok_or_else(error)
                    };
                    match record {
                        ["dep", target, when] if name(target) && node.builder.is_some() => {
                            if node.deps.insert(target, condition(when)?).is_some() {
                                return Err(error());
                            }
                        }
                        [kind @ ("source" | "patch"), digest] if node.builder.is_some() => {
                            narinfo::digest(digest).map_err(|_| error())?;
                            let files = if *kind == "source" {
                                &mut node.sources
                            } else {
                                &mut node.patches
                            };
                            if files.contains(digest) {
                                return Err(error());
                            }
                            files.push(digest);
                        }
                        ["arg", when, value] if node.builder.is_some() => {
                            node.args.push((condition(when)?, value));
                        }
                        ["env", key, value] if node.builder.is_some() => {
                            let mut bytes = key.bytes();
                            if !bytes
                                .next()
                                .is_some_and(|b| b.is_ascii_alphabetic() || b == b'_')
                                || !bytes.all(|b| b.is_ascii_alphanumeric() || b == b'_')
                                || node.env.insert(key, value).is_some()
                            {
                                return Err(error());
                            }
                        }
                        ["ref", reference] if catalog::store_path(reference) => {
                            if !node.refs.insert(reference) {
                                return Err(error());
                            }
                        }
                        _ => return Err(error()),
                    }
                }
            }
        }
        for (&id, node) in &recipe.nodes {
            if let Some((owner, _)) = node.builder {
                if node.deps.get(owner) != Some(&Condition(None)) {
                    return Err(format!(
                        "builder of {id} needs an unconditional dependency on {owner}"
                    ));
                }
            }
        }
        if recipe.order(None)?.len() != recipe.nodes.len() {
            return Err("recipe contains unreachable nodes".into());
        }
        recipe.check_flags(&recipe.defaults())?;
        Ok(recipe)
    }

    pub(super) fn defaults(&self) -> BTreeMap<&'a str, bool> {
        self.flags
            .iter()
            .map(|(&flag, &(state, _))| (flag, state))
            .collect()
    }

    pub(super) fn check_flags(&self, flags: &BTreeMap<&str, bool>) -> Result<(), String> {
        for &(flag, required) in &self.requires {
            if flags[flag] && !flags[required] {
                return Err(format!("flag {flag}=1 requires {required}=1"));
            }
        }
        Ok(())
    }

    pub(super) fn order(
        &self,
        flags: Option<&BTreeMap<&str, bool>>,
    ) -> Result<Vec<&'a str>, String> {
        let mut active = BTreeSet::new();
        let mut finished = BTreeSet::new();
        let mut order = Vec::new();
        self.visit(self.root, flags, &mut active, &mut finished, &mut order)?;
        Ok(order)
    }

    fn visit(
        &self,
        id: &'a str,
        flags: Option<&BTreeMap<&str, bool>>,
        active: &mut BTreeSet<&'a str>,
        finished: &mut BTreeSet<&'a str>,
        order: &mut Vec<&'a str>,
    ) -> Result<(), String> {
        if finished.contains(id) {
            return Ok(());
        }
        let node = self
            .nodes
            .get(id)
            .ok_or_else(|| format!("unknown recipe node {id}"))?;
        if !active.insert(id) {
            return Err(format!("cycle at recipe node {id}"));
        }
        for (&dependency, &condition) in &node.deps {
            if flags.is_none_or(|flags| condition.matches(flags)) {
                self.visit(dependency, flags, active, finished, order)?;
            }
        }
        active.remove(id);
        finished.insert(id);
        order.push(id);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const VALID: &str = include_str!("../../tests/fixtures/source-plan/recipe.tsv");

    #[test]
    fn rejects_invalid_signed_recipe_shapes_before_planning() {
        assert!(Recipe::parse(VALID).is_ok());
        let cases = [
            ("nit-source-v1", "nit-source-v9", "recipe header"),
            ("x86_64-linux", "unknown", "recipe identity"),
            (
                "bin/fixture-builder",
                "bin/../fixture-builder",
                "recipe record",
            ),
            (
                "dep\tbase\t-",
                "dep\tbase\tchecks",
                "unconditional dependency",
            ),
            ("dep\thelper\t-", "dep\tunknown\t-", "unknown recipe node"),
            ("dep\thelper\t-", "dep\tdemo\t-", "cycle"),
            ("dep\tstrict\tstrict", "dep\tdemo\tstrict", "cycle"),
            (
                "dep\thelper\t-",
                "dep\thelper\t-\ndep\thelper\t-",
                "repeated recipe record",
            ),
            ("dep\tstrict\tstrict\n", "", "unreachable nodes"),
            (
                "dep\trunner\tchecks",
                "dep\trunner\tunknown",
                "recipe record",
            ),
            ("node\thelper", "node\tbase", "repeated recipe record"),
            (
                "env\tLC_ALL\tC",
                "env\tLC_ALL\tC\nenv\tLC_ALL\tPOSIX",
                "repeated recipe record",
            ),
            (
                "flag\tstrict\t0",
                "flag\tstrict\t1",
                "flag strict=1 requires checks=1",
            ),
            ("arg\t-\t--prepare", "arg\t-\t\x1b", "recipe encoding"),
        ];
        for (old, new, why) in cases {
            let changed = VALID.replacen(old, new, 1);
            assert_ne!(changed, VALID);
            let message = Recipe::parse(&changed).err().unwrap();
            assert!(message.contains(why), "{old:?} => {new:?}: {message}");
        }
    }
}
