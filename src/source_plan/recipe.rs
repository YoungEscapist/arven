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

/// One optional, separately hashed output. It can only add an entry to
/// the selected package set. It cannot change a signed node in place.
pub(super) struct Component<'a> {
    pub package: &'a str,
    pub root: &'a str,
}

/// One selector replaces the default output with a separate, signed leaf.
/// The package in the header is both the logical name and the default attr.
#[derive(Clone, Copy)]
pub(super) struct Variant<'a> {
    pub flag: &'a str,
    pub package: &'a str,
    pub root: &'a str,
}

pub(super) struct Recipe<'a> {
    pub revision: &'a str,
    pub index_hash: &'a str,
    pub build_system: &'a str,
    pub system: &'a str,
    pub package: &'a str,
    pub root: &'a str,
    pub components: BTreeMap<&'a str, Component<'a>>,
    pub variant: Option<Variant<'a>>,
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
        let [version @ ("nit-source-v1" | "nit-source-components-v1" | "nit-source-variants-v1"), revision, index_hash, build_system, system, package, root] =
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
        let components = *version == "nit-source-components-v1";
        let variants = *version == "nit-source-variants-v1";
        let conditional = *version == "nit-source-v1";
        let mut recipe = Self {
            revision,
            index_hash,
            build_system,
            system,
            package,
            root,
            flags: BTreeMap::new(),
            components: BTreeMap::new(),
            variant: None,
            requires: BTreeSet::new(),
            nodes: BTreeMap::new(),
        };
        let mut current = None;
        let mut paths = BTreeSet::new();
        for (i, line) in lines.enumerate() {
            let fields: Vec<_> = line.split('\t').collect();
            let error = || format!("invalid or repeated recipe record at line {}", i + 2);
            match fields.as_slice() {
                ["variant", flag, attr, node, reason]
                    if variants
                        && current.is_none()
                        && recipe.variant.is_none()
                        && name(flag)
                        && name(attr)
                        && name(node)
                        && *attr != recipe.package
                        && *node != recipe.root
                        && !reason.is_empty() =>
                {
                    recipe.flags.insert(flag, (false, reason));
                    recipe.variant = Some(Variant {
                        flag,
                        package: attr,
                        root: node,
                    });
                }
                ["component", flag, attr, node, reason]
                    if components
                        && current.is_none()
                        && name(flag)
                        && name(attr)
                        && name(node)
                        && !reason.is_empty() =>
                {
                    if recipe.components.len() == MAX_FLAGS
                        || *attr == recipe.package
                        || *node == recipe.root
                        || recipe
                            .components
                            .values()
                            .any(|c| c.package == *attr || c.root == *node)
                        || recipe.flags.insert(flag, (false, reason)).is_some()
                    {
                        return Err(error());
                    }
                    recipe.components.insert(
                        flag,
                        Component {
                            package: attr,
                            root: node,
                        },
                    );
                }
                ["flag", flag, state @ ("0" | "1"), reason]
                    if conditional && current.is_none() && name(flag) && !reason.is_empty() =>
                {
                    if recipe.flags.len() == MAX_FLAGS
                        || recipe.flags.insert(flag, (*state == "1", reason)).is_some()
                    {
                        return Err(error());
                    }
                }
                ["requires", flag, required] if conditional && current.is_none() => {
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
                        if !conditional {
                            return Err(error());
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
        if components && recipe.components.is_empty() {
            return Err("component recipe must declare at least one component".into());
        }
        if variants && recipe.variant.is_none() {
            return Err("variant recipe must declare one alternative".into());
        }
        if recipe.order(None)?.len() != recipe.nodes.len() {
            return Err("recipe contains unreachable nodes".into());
        }
        if let Some(alternate) = recipe.variant {
            // Neither recipe may smuggle the other leaf into a build or a
            // runtime closure. Shared dependencies below them are fine.
            for root in [recipe.root, alternate.root] {
                let item = &recipe.nodes[root];
                if item.builder.is_none()
                    || recipe.nodes.iter().any(|(&id, node)| {
                        node.deps.contains_key(root)
                            || (id != root && node.refs.contains(item.output))
                    })
                {
                    return Err("variant must be an independent build leaf".into());
                }
            }
            // An output must not reference an undeclared package or a
            // dependency exclusive to the other variant's build graph.
            for state in [false, true] {
                let flags = BTreeMap::from([(alternate.flag, state)]);
                let order = recipe.order(Some(&flags))?;
                let available: BTreeSet<_> =
                    order.iter().map(|id| recipe.nodes[id].output).collect();
                if order
                    .iter()
                    .any(|id| !recipe.nodes[id].refs.is_subset(&available))
                {
                    return Err("variant reference outside selected build graph".into());
                }
            }
        }
        for component in recipe.components.values() {
            let item = &recipe.nodes[component.root];
            if item.builder.is_none()
                || !item.deps.contains_key(recipe.root)
                || !item.refs.contains(recipe.nodes[recipe.root].output)
            {
                return Err("component must directly use its base package".into());
            }
            // Optional outputs may not be prerequisites of other nodes. A
            // disabled component can never be pulled back in by a reference.
            if recipe.nodes.iter().any(|(&id, node)| {
                node.deps.contains_key(component.root)
                    || (id != component.root && node.refs.contains(item.output))
            }) {
                return Err("component must be an independent leaf".into());
            }
        }
        recipe.check_flags(&recipe.defaults())?;
        Ok(recipe)
    }

    pub(super) fn selected(&self, flags: &BTreeMap<&str, bool>) -> (&'a str, &'a str) {
        match self.variant {
            Some(v) if flags.get(v.flag) == Some(&true) => (v.package, v.root),
            _ => (self.package, self.root),
        }
    }

    pub(super) fn roots(&self, flags: Option<&BTreeMap<&str, bool>>) -> Vec<&'a str> {
        if let Some(v) = self.variant {
            return match flags {
                None => vec![self.root, v.root],
                Some(flags) => vec![self.selected(flags).1],
            };
        }
        let mut roots = vec![self.root];
        for (&flag, component) in &self.components {
            if flags.is_none_or(|selected| selected[flag]) {
                roots.push(component.root);
            }
        }
        roots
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
        for root in self.roots(flags) {
            self.visit(root, flags, &mut active, &mut finished, &mut order)?;
        }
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

    const ADDON: &str = "/nix/store/55555555555555555555555555555555-addon";
    const DEMO: &str = "/nix/store/44444444444444444444444444444444-plan-demo-demo";
    const RECORD: &str = "component\theader\tplan-header\textra\tinclude header\n";

    fn extended() -> String {
        let base = include_str!("../../tests/fixtures/source-plan/image-recipe.tsv")
            .replacen("nit-source-v1", "nit-source-components-v1", 1)
            .replacen("node\tbase", &format!("{RECORD}node\tbase"), 1);
        format!("{base}node\textra\t{ADDON}\tsha256:11dmqvq1sxn9rz7bhdmlmqpq9hd7y0j24a9gab356jy4nrqmvnsp\t152\tbase\tbin/build\ndep\tbase\t-\ndep\tdemo\t-\nref\t{DEMO}\n")
    }

    const ALTERNATIVE: &str = "variant\tcompact\tplan-small\textra\tuse only the base\n";

    fn alternatives() -> String {
        extended()
            .replace("nit-source-components-v1", "nit-source-variants-v1")
            .replace(RECORD, ALTERNATIVE)
            .replace(&format!("dep\tdemo\t-\nref\t{DEMO}\n"), "")
    }

    #[test]
    fn variant_selects_one_complete_build_closure() {
        let text = alternatives();
        let recipe = Recipe::parse(&text).unwrap();
        let mut flags = recipe.defaults();
        assert_eq!(flags, BTreeMap::from([("compact", false)]));
        assert_eq!(recipe.selected(&flags), ("plan-demo", "demo"));
        assert_eq!(
            recipe.order(Some(&flags)).unwrap(),
            ["base", "helper", "runner", "demo"]
        );
        flags.insert("compact", true);
        assert_eq!(recipe.selected(&flags), ("plan-small", "extra"));
        assert_eq!(recipe.order(Some(&flags)).unwrap(), ["base", "extra"]);
        assert_eq!(recipe.roots(None), ["demo", "extra"]);
        assert_eq!(recipe.order(None).unwrap().len(), 5);
    }

    #[test]
    fn variants_are_separate_and_cannot_merge_build_graphs() {
        let valid = alternatives();
        for bad in [
            valid.replace("nit-source-variants-v1", "nit-source-v1"),
            valid.replace("nit-source-variants-v1", "nit-source-components-v1"),
            valid.replace(ALTERNATIVE, ""),
            valid.replace(ALTERNATIVE, &ALTERNATIVE.repeat(2)),
            valid.replace(ALTERNATIVE, RECORD),
            valid.replace(ALTERNATIVE, &format!("{ALTERNATIVE}flag\tmore\t1\tflag\n")),
            valid.replace("plan-small", "plan-demo"),
            valid.replace("\textra\tuse", "\tdemo\tuse"),
            valid.replace("\textra\tuse", "\tmissing\tuse"),
            valid.replace("dep\thelper\t-", "dep\thelper\tcompact"),
            valid.replace("dep\thelper\t-", "arg\tcompact\t-x"),
            valid.replace(ADDON, DEMO),
            format!("{valid}dep\tdemo\t-\n"),
            format!("{valid}ref\t{DEMO}\n"),
            format!("{valid}ref\t/nix/store/22222222222222222222222222222222-plan-demo-runner\n"),
            valid.replace("dep\trunner\t-", &format!("dep\trunner\t-\nref\t{ADDON}")),
            valid.replace("dep\trunner\t-", "dep\trunner\t-\ndep\textra\t-"),
            valid.replace("\tbase\tbin/build\ndep\tbase\t-\n", "\t-\t-\n"),
        ] {
            assert!(Recipe::parse(&bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn variant_index_binds_both_paths_and_disallows_binary_aliases() {
        let text = alternatives();
        let recipe = Recipe::parse(&text).unwrap();
        let entries = format!("nit-index-v1\t{}\t4\nx86_64-linux\talias\t1\t{ADDON}\nx86_64-linux\tbase-alias\t1\t{DEMO}\nx86_64-linux\tplan-demo\t1\t{DEMO}\nx86_64-linux\tplan-small\t1\t{ADDON}\n", recipe.revision);
        let pick = |flags, binary| {
            super::super::select_outputs(
                &recipe,
                catalog::parse(&entries).unwrap(),
                recipe.index_hash,
                binary,
                flags,
            )
        };
        let empty = BTreeMap::new();
        let on = BTreeMap::from([("compact", true)]);
        assert_eq!(pick(None, None).unwrap().roots, [DEMO, ADDON]);
        assert_eq!(pick(Some(&empty), None).unwrap().roots, [DEMO]);
        assert_eq!(pick(Some(&on), None).unwrap().roots, [ADDON]);
        for flags in [&empty, &on] {
            for binary in ["plan-demo", "plan-small", "alias", "base-alias"] {
                assert!(pick(Some(flags), Some(binary)).is_err());
            }
        }
        for (attr, wrong) in [("plan-demo", ADDON), ("plan-small", DEMO)] {
            let from = if wrong == ADDON { DEMO } else { ADDON };
            let damaged = entries.replace(
                &format!("\t{attr}\t1\t{from}"),
                &format!("\t{attr}\t1\t{wrong}"),
            );
            for flags in [&empty, &on] {
                assert!(super::super::select_outputs(
                    &recipe,
                    catalog::parse(&damaged).unwrap(),
                    recipe.index_hash,
                    None,
                    Some(flags)
                )
                .is_err());
            }
        }
    }

    #[test]
    fn components_are_opt_in_and_keep_the_same_base_order() {
        let text = extended();
        let recipe = Recipe::parse(&text).unwrap();
        let mut flags = recipe.defaults();
        assert_eq!(flags, BTreeMap::from([("header", false)]));
        let base = recipe.order(Some(&flags)).unwrap();
        assert_eq!(base, ["base", "helper", "runner", "demo"]);
        flags.insert("header", true);
        let full = recipe.order(Some(&flags)).unwrap();
        assert_eq!(full, recipe.order(None).unwrap());
        assert_eq!(&full[..base.len()], &base);
        assert_eq!(full.last(), Some(&"extra"));
    }

    #[test]
    fn components_cannot_rewrite_or_condition_the_base_graph() {
        let valid = extended();
        let cases = [
            ("nit-source-components-v1", "nit-source-v1", "recipe record"),
            (RECORD, "", "at least one component"),
            ("plan-header", "plan-demo", "recipe record"),
            ("\textra\tinclude", "\tdemo\tinclude", "recipe record"),
            (
                "\textra\tinclude",
                "\tmissing\tinclude",
                "unknown recipe node",
            ),
            (
                "node\tbase",
                "flag\tchecks\t0\ttest\nnode\tbase",
                "recipe record",
            ),
            ("dep\tdemo\t-\n", "", "directly use"),
            ("dep\tdemo\t-", "dep\tdemo\theader", "recipe record"),
            (
                "dep\tdemo\t-",
                "arg\t!header\t--skip\ndep\tdemo\t-",
                "recipe record",
            ),
            (
                "dep\tdemo\t-\nref",
                "dep\tdemo\t-\nrefused",
                "recipe record",
            ),
            (
                "node\tbase",
                "component\tother\tplan-header\tother\ttest\nnode\tbase",
                "recipe record",
            ),
            (
                "node\tbase",
                "component\tother\tplan-other\textra\ttest\nnode\tbase",
                "recipe record",
            ),
            (
                "node\tbase",
                "component\theader\tplan-other\tother\ttest\nnode\tbase",
                "recipe record",
            ),
        ];
        for (old, new, why) in cases {
            let text = valid.replacen(old, new, 1);
            assert_ne!(valid, text);
            let error = Recipe::parse(&text).err().unwrap();
            assert!(error.contains(why), "{old:?} => {new:?}: {error}");
        }
        let no_ref = valid.strip_suffix(&format!("ref\t{DEMO}\n")).unwrap();
        assert!(Recipe::parse(no_ref)
            .err()
            .unwrap()
            .contains("directly use"));
        let leak = valid.replacen("node\textra", &format!("ref\t{ADDON}\nnode\textra"), 1);
        assert!(Recipe::parse(&leak)
            .err()
            .unwrap()
            .contains("independent leaf"));
    }

    #[test]
    fn component_catalogue_binds_disabled_outputs_and_blocks_binary_aliases() {
        let text = extended();
        let recipe = Recipe::parse(&text).unwrap();
        let entries = format!("nit-index-v1\t{}\t3\nx86_64-linux\talias\t1\t{ADDON}\nx86_64-linux\tplan-demo\t1\t{DEMO}\nx86_64-linux\tplan-header\t1\t{ADDON}\n", recipe.revision);
        let catalog = || catalog::parse(&entries).unwrap();
        let flags = recipe.defaults();
        let select = |binary| {
            super::super::select_outputs(
                &recipe,
                catalog(),
                recipe.index_hash,
                binary,
                Some(&flags),
            )
        };
        assert_eq!(select(None).unwrap().roots, [DEMO]);
        assert!(select(Some("alias")).err().unwrap().contains("aliases"));
        assert!(select(Some("plan-header"))
            .err()
            .unwrap()
            .contains("source component"));
        let wrong = entries.replace(ADDON, DEMO);
        let bad = super::super::select_outputs(
            &recipe,
            catalog::parse(&wrong).unwrap(),
            recipe.index_hash,
            None,
            Some(&flags),
        );
        assert!(bad.err().unwrap().contains("component does not match"));
        let all = super::super::select_outputs(&recipe, catalog(), recipe.index_hash, None, None)
            .unwrap();
        assert_eq!(all.roots, [DEMO, ADDON]);
    }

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
