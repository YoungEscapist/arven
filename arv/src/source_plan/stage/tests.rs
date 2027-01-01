use super::super::describe;
use super::*;
use std::os::unix::fs::symlink;
use std::sync::atomic::{AtomicUsize, Ordering};

const RECIPE: &str = include_str!("../../../tests/fixtures/source-plan/recipe.tsv");
const BASE_NAR: &[u8] = include_bytes!(
    "../../../tests/fixtures/source-plan/inputs/11dmqvq1sxn9rz7bhdmlmqpq9hd7y0j24a9gab356jy4nrqmvnsp.nar"
);
const DEMO_NAR: &[u8] = include_bytes!("../../../tests/fixtures/source-plan/root.nar");
const SOURCE: &[u8] = include_bytes!(
    "../../../tests/fixtures/source-plan/inputs/1cf18sapbhyyy47krw51xb35c1901qv6bd3c3a74hm0w4mb95rs3"
);
const PATCH: &[u8] = b"synthetic patch for build staging\n";

struct Temp(PathBuf);

impl Temp {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let id = NEXT.fetch_add(1, Ordering::Relaxed);
        let path = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(format!("nit-stage-test-{}-{id}", std::process::id()));
        fs::DirBuilder::new().mode(0o700).create(&path).unwrap();
        Self(path)
    }
}

impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

struct Fixture {
    temp: Temp,
    cache: PathBuf,
    patch_digest: String,
}

fn digest_name(digest: &str) -> &str {
    digest.strip_prefix("sha256:").unwrap()
}

fn names(path: &Path) -> BTreeSet<String> {
    path.read_dir()
        .unwrap()
        .map(|entry| entry.unwrap().file_name().into_string().unwrap())
        .collect()
}

fn expected_names(names: &[&str]) -> BTreeSet<String> {
    names.iter().map(|name| (*name).to_owned()).collect()
}

impl Fixture {
    fn new() -> Self {
        let temp = Temp::new();
        let cache = temp.0.join("cache");
        fs::create_dir(&cache).unwrap();
        let patch_digest = sodium::sha256_nix32(PATCH).unwrap();
        let fixture = Self {
            temp,
            cache,
            patch_digest,
        };
        let recipe = fixture.recipe();
        for (id, nar) in [("base", BASE_NAR), ("demo", DEMO_NAR)] {
            let name = digest_name(recipe.nodes[id].digest);
            fs::write(fixture.cache.join(format!("{name}.nar")), nar).unwrap();
        }
        let source = digest_name(recipe.nodes["target"].sources[0]);
        fs::write(fixture.cache.join(source), SOURCE).unwrap();
        fs::write(
            fixture.cache.join(digest_name(&fixture.patch_digest)),
            PATCH,
        )
        .unwrap();
        fixture
    }

    fn recipe(&self) -> Recipe<'_> {
        let mut recipe = Recipe::parse(RECIPE).unwrap();
        // The small base NAR is a plain file with no store references.
        let base = recipe.nodes.get_mut("base").unwrap();
        base.refs.clear();
        let (base_digest, base_size) = (base.digest, base.size);
        let runner = recipe.nodes.get_mut("runner").unwrap();
        runner.digest = base_digest;
        runner.size = base_size;

        // Build a fresh leaf using the original demo NAR as its builder.
        let demo = &recipe.nodes["demo"];
        let source = demo.sources[0];
        let deps = BTreeMap::from([
            ("base", demo.deps["base"]),
            ("demo", demo.deps["helper"]),
            ("runner", demo.deps["runner"]),
        ]);
        let digest = recipe.nodes["helper"].digest;
        let size = recipe.nodes["helper"].size;
        recipe.root = "target";
        recipe.nodes.insert(
            "target",
            Node {
                output: "/nix/store/55555555555555555555555555555555-plan-demo-target",
                digest,
                size,
                builder: Some(("demo", "bin/demo")),
                deps,
                sources: vec![source],
                patches: vec![source, &self.patch_digest],
                args: Vec::new(),
                env: BTreeMap::new(),
                refs: BTreeSet::new(),
            },
        );
        recipe
    }

    fn plan<'a>(
        &self,
        recipe: &Recipe<'a>,
        flags: &BTreeMap<&str, bool>,
    ) -> (CachedNodes<'a>, Inputs<'_>) {
        let mut inputs = Inputs::new(&self.cache).unwrap();
        let (_, cached) =
            describe(recipe, "test-recipe", flags, &BTreeMap::new(), &mut inputs).unwrap();
        inputs.require_complete().unwrap();
        (cached, inputs)
    }
}

#[test]
fn build_stages_active_dependencies_and_distinct_sources_and_patches() {
    let lab = Fixture::new();
    let recipe = lab.recipe();
    let target = &recipe.nodes["target"];
    let store_name = |id| recipe.nodes[id].output.strip_prefix("/nix/store/").unwrap();
    let source = digest_name(target.sources[0]);
    let patch = digest_name(&lab.patch_digest);
    for checks in [false, true] {
        let mut flags = recipe.defaults();
        flags.insert("checks", checks);
        let (cached, inputs) = lab.plan(&recipe, &flags);
        let dest = lab.temp.0.join(if checks { "checks" } else { "default" });
        build(&recipe, "target", &flags, &cached, &inputs, &dest).unwrap();

        assert_eq!(fs::metadata(&dest).unwrap().mode() & 0o777, 0o700);
        assert_eq!(names(&dest), expected_names(&["inputs", "nix"]));
        assert_eq!(names(&dest.join("nix")), expected_names(&["store"]));
        let store = dest.join("nix/store");
        let mut expected = expected_names(&[store_name("base"), store_name("demo")]);
        if checks {
            expected.insert(store_name("runner").to_owned());
        }
        assert_eq!(names(&store), expected);
        for (id, nar) in [("base", BASE_NAR), ("demo", DEMO_NAR), ("runner", BASE_NAR)] {
            if id == "runner" && !checks {
                continue;
            }
            let item = store.join(store_name(id));
            assert_eq!(output::dump_nar(&recipe.nodes[id], &item).unwrap(), nar);
        }
        let demo = store.join(store_name("demo"));
        assert_eq!(
            fs::metadata(demo.join("bin/demo")).unwrap().mode() & 0o777,
            0o755
        );
        assert_eq!(
            fs::read_link(demo.join("link")).unwrap(),
            Path::new(recipe.nodes["helper"].output).join("bin/fixture")
        );

        let staged_inputs = dest.join("inputs");
        assert_eq!(names(&staged_inputs), expected_names(&[source, patch]));
        for (name, bytes) in [(source, SOURCE), (patch, PATCH)] {
            let file = staged_inputs.join(name);
            let mode = file.symlink_metadata().unwrap();
            assert!(mode.is_file());
            assert_eq!(mode.mode() & 0o222, 0);
            assert_eq!(fs::read(file).unwrap(), bytes);
            assert_eq!(fs::read(lab.cache.join(name)).unwrap(), bytes);
        }
    }
    assert_eq!(
        names(&lab.temp.0),
        expected_names(&["cache", "checks", "default"])
    );
}

#[test]
fn build_cleans_up_after_late_source_hash_and_type_failures() {
    let lab = Fixture::new();
    let recipe = lab.recipe();
    let flags = recipe.defaults();
    let (cached, inputs) = lab.plan(&recipe, &flags);
    let source = lab
        .cache
        .join(digest_name(recipe.nodes["target"].sources[0]));
    let dest = lab.temp.0.join("stage");
    fs::write(&source, vec![b'x'; SOURCE.len()]).unwrap();
    let err = build(&recipe, "target", &flags, &cached, &inputs, &dest).unwrap_err();
    assert!(
        err.contains("recipe input hash or length mismatch"),
        "{err}"
    );
    assert_eq!(names(&lab.temp.0), expected_names(&["cache"]));

    fs::remove_file(&source).unwrap();
    let original = lab.cache.join("original-source");
    fs::write(&original, SOURCE).unwrap();
    symlink(&original, &source).unwrap();
    let err = build(&recipe, "target", &flags, &cached, &inputs, &dest).unwrap_err();
    assert!(
        err.contains("expected regular file for build input"),
        "{err}"
    );
    assert_eq!(fs::read_link(&source).unwrap(), original);
    assert_eq!(names(&lab.temp.0), expected_names(&["cache"]));

    fs::remove_file(&source).unwrap();
    fs::rename(original, &source).unwrap();
    build(&recipe, "target", &flags, &cached, &inputs, &dest).unwrap();
    assert_eq!(
        fs::read(dest.join("inputs").join(source.file_name().unwrap())).unwrap(),
        SOURCE
    );
    assert_eq!(names(&lab.temp.0), expected_names(&["cache", "stage"]));
}

#[test]
fn build_rejects_cached_nar_with_inexact_store_references() {
    let lab = Fixture::new();
    let mut recipe = lab.recipe();
    let missing = recipe.nodes["target"].output;
    recipe.nodes.get_mut("demo").unwrap().refs.insert(missing);
    let flags = recipe.defaults();
    let (cached, inputs) = lab.plan(&recipe, &flags);
    let dest = lab.temp.0.join("stage");
    let err = build(&recipe, "target", &flags, &cached, &inputs, &dest).unwrap_err();
    assert!(
        err.contains(&format!("missing output store reference {missing}")),
        "{err}"
    );
    assert_eq!(names(&lab.temp.0), expected_names(&["cache"]));
}

#[test]
fn build_rejects_symlink_parent_and_preserves_existing_destination() {
    let lab = Fixture::new();
    let recipe = lab.recipe();
    let flags = recipe.defaults();
    let (cached, inputs) = lab.plan(&recipe, &flags);

    let real = lab.temp.0.join("real");
    fs::create_dir(&real).unwrap();
    let linked = lab.temp.0.join("linked");
    symlink(&real, &linked).unwrap();
    let err = build(
        &recipe,
        "target",
        &flags,
        &cached,
        &inputs,
        &linked.join("stage"),
    )
    .unwrap_err();
    assert!(
        err.contains("expected a real staging parent directory"),
        "{err}"
    );
    assert!(names(&real).is_empty());

    let dest = lab.temp.0.join("stage");
    for expected in ["file", "symlink"] {
        if expected == "file" {
            fs::write(&dest, b"preserve me").unwrap();
        } else {
            symlink("real/absent", &dest).unwrap();
        }
        let err = build(&recipe, "target", &flags, &cached, &inputs, &dest).unwrap_err();
        assert!(err.contains("staging directory already exists"), "{err}");
        if expected == "file" {
            assert_eq!(fs::read(&dest).unwrap(), b"preserve me");
        } else {
            assert_eq!(fs::read_link(&dest).unwrap(), Path::new("real/absent"));
        }
        fs::remove_file(&dest).unwrap();
    }
    assert_eq!(
        names(&lab.temp.0),
        expected_names(&["cache", "linked", "real"])
    );
    assert!(names(&real).is_empty());
}

#[test]
fn publish_preserves_empty_directory_created_during_population() {
    let temp = Temp::new();
    let dest = temp.0.join("stage");
    let mut inode = None;
    let err = publish(&dest, |private| {
        fs::write(private.join("payload"), b"staged").unwrap();
        assert!(!dest.exists());
        fs::create_dir(&dest).unwrap();
        inode = Some(dest.symlink_metadata().unwrap().ino());
        Ok(())
    })
    .unwrap_err();
    let exists = io::Error::from(io::ErrorKind::AlreadyExists);
    // Compare the surviving entry, since plain rename may replace an empty directory.
    assert!(err.starts_with(&dest.display().to_string()), "{err}");
    assert!(
        err.contains(&exists.to_string()) || err.contains("(os error 17)"),
        "{err}"
    );
    assert_eq!(Some(dest.symlink_metadata().unwrap().ino()), inode);
    assert!(names(&dest).is_empty());
    assert_eq!(names(&temp.0), expected_names(&["stage"]));
}
