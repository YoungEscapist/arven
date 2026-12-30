use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::Write;
use std::os::unix::fs::{symlink, PermissionsExt};
use std::os::unix::net::UnixListener;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};

const BASE_NAR: &str = "11dmqvq1sxn9rz7bhdmlmqpq9hd7y0j24a9gab356jy4nrqmvnsp.nar";
const ROOT_NAR: &str = "10kmbawz25md3c0kfb52wgl0zh58bzn0mjaksksp60r7mywkknvy.nar";
const SOURCE: &str = "1cf18sapbhyyy47krw51xb35c1901qv6bd3c3a74hm0w4mb95rs3";
const PATCH: &str = "06bb3f1ds5b2zb6z81wv1cdcw51wzig76bjil5pi3dk423f6ac8z";

fn fixture() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/source-plan")
}

struct Temp(PathBuf);

impl Temp {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let path = std::env::temp_dir().join(format!(
            "nit-source-plan-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&path).unwrap();
        fs::create_dir(path.join("inputs")).unwrap();
        for name in [BASE_NAR, SOURCE] {
            fs::copy(
                fixture().join("inputs").join(name),
                path.join("inputs").join(name),
            )
            .unwrap();
        }
        Self(path)
    }

    fn command(&self, replacements: &[(&str, &str)], extra: &[&str]) -> Output {
        let fixture = fixture();
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_nit"));
        cmd.env_clear()
            .env("PATH", "")
            .env("HOME", &self.0)
            .current_dir(&self.0);
        cmd.arg("source-plan");
        for (option, value) in [
            ("--index", fixture.join("index.tsv")),
            ("--index-key", fixture.join("index.pub")),
            ("--index-signature", fixture.join("index.sig")),
            ("--recipe", fixture.join("recipe.tsv")),
            ("--recipe-key", fixture.join("recipe.pub")),
            ("--recipe-signature", fixture.join("recipe.sig")),
            ("--build-system", "x86_64-linux".into()),
            ("--system", "x86_64-linux".into()),
            ("--package", "plan-demo".into()),
            ("--inputs", "inputs".into()),
        ] {
            let replaced = replacements.iter().find(|&&(flag, _)| flag == option);
            let value = replaced.map_or(value.as_path(), |(_, value)| Path::new(value));
            cmd.arg(option).arg(value);
        }
        cmd.args(extra).output().unwrap()
    }
}

impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn rejected(out: Output, why: &str) {
    assert_eq!(out.status.code(), Some(2), "{out:?}");
    assert!(out.stdout.is_empty(), "{out:?}");
    assert!(
        String::from_utf8_lossy(&out.stderr).contains(why),
        "{out:?}"
    );
}

fn success(out: Output) -> String {
    assert!(out.status.success() && out.stderr.is_empty(), "{out:?}");
    String::from_utf8(out.stdout).unwrap()
}

fn names(lines: &str, tag: &str) -> Vec<String> {
    lines
        .lines()
        .filter_map(|line| {
            let mut fields = line.split('\t');
            (fields.next() == Some(tag)).then(|| fields.next().unwrap().to_owned())
        })
        .collect()
}

#[test]
fn flag_matrix_and_dependency_order() {
    // The expected node lists are independent of the recipe parser.
    let cases: &[(_, _, &[_])] = &[
        ("0", "0", &["base", "helper", "demo"]),
        ("0", "1", &[]),
        ("1", "0", &["base", "helper", "runner", "demo"]),
        ("1", "1", &["base", "helper", "runner", "strict", "demo"]),
    ];
    let temp = Temp::new();
    let mut queries = Vec::new();
    let mut expected = Vec::new();
    for &(checks, strict, nodes) in cases {
        let checks_arg = format!("checks={checks}");
        let strict_arg = format!("strict={strict}");
        let out = temp.command(&[], &["--flag", &checks_arg, "--flag", &strict_arg]);
        // The existing Rattle predicate is start(a,b,c) = a && b && !c.
        // Set a=1 to detect the rejected implication strict && !checks.
        queries.push(format!("start 1 {strict} {checks}"));
        expected.push(if nodes.is_empty() { "1" } else { "0" });
        if nodes.is_empty() {
            rejected(out, "flag strict=1 requires checks=1");
            continue;
        }
        let text = success(out);
        assert_eq!(names(&text, "node"), nodes);
        assert!(text.contains(&format!("flag\tchecks\t{checks}\trequested\t")));
        assert!(text.contains(&format!("flag\tstrict\t{strict}\trequested\t")));
        assert_eq!(text.contains("arg\tdemo\t--strict\n"), strict == "1");
        assert_eq!(text.contains("arg\tdemo\t--checks\n"), checks == "1");
        assert_eq!(text.contains("arg\tdemo\t--skip-checks\n"), checks == "0");

        let rank: BTreeMap<_, _> = nodes.iter().enumerate().map(|(i, &id)| (id, i)).collect();
        let mut edges = BTreeSet::new();
        for edge in text.lines().filter_map(|line| line.strip_prefix("dep\t")) {
            let (dependent, prerequisite) = edge.split_once('\t').unwrap();
            assert!(rank[dependent] > rank[prerequisite], "{edge}");
            assert!(edges.insert((dependent, prerequisite)));
            queries.push(format!(
                "ordered {} {}",
                rank[dependent], rank[prerequisite]
            ));
            expected.push("1");
        }
        let mut expected_edges =
            BTreeSet::from([("helper", "base"), ("demo", "base"), ("demo", "helper")]);
        if checks == "1" {
            expected_edges.insert(("demo", "runner"));
        }
        if strict == "1" {
            expected_edges.extend([("demo", "strict"), ("strict", "base")]);
        }
        assert_eq!(edges, expected_edges);
    }

    if let Some(engine) = std::env::var_os("NIT_RATTLE_ENGINE") {
        queries.extend(["ordered 1 1".into(), "ordered 0 1".into()]);
        expected.extend(["0", "0"]);
        let mut child = Command::new(engine)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        writeln!(child.stdin.take().unwrap(), "{}", queries.join("\n")).unwrap();
        let out = child.wait_with_output().unwrap();
        assert_eq!(success(out).lines().collect::<Vec<_>>(), expected);
    }
}

#[test]
fn offline_inventory_and_cached_root_do_not_change_files() {
    let temp = Temp::new();
    let original = success(temp.command(&[], &["--flag", "checks=1"]));
    assert!(original.contains("flag\tstrict\t0\tdefault\t"));
    assert!(original.contains("node\tbase\tcached-nar\t"));
    assert!(original.contains("node\trunner\tmissing-cache\t"));
    assert!(original.contains("node\tdemo\tplan-build\t"));
    assert!(original.contains(&format!("source\tdemo\tverified\tsha256:{SOURCE}\n")));
    assert!(original.contains(&format!("patch\tdemo\tmissing\tsha256:{PATCH}\n")));
    assert!(original.contains("env\tdemo\tLC_ALL\tC\n"));
    assert_eq!(temp.0.read_dir().unwrap().count(), 1);
    let inputs = temp.0.join("inputs");
    assert_eq!(inputs.read_dir().unwrap().count(), 2);
    for name in [BASE_NAR, SOURCE] {
        assert_eq!(
            fs::read(inputs.join(name)).unwrap(),
            fs::read(fixture().join("inputs").join(name)).unwrap()
        );
    }

    fs::copy(fixture().join("root.nar"), inputs.join(ROOT_NAR)).unwrap();
    let cached = success(temp.command(&[], &["--flag", "checks=1"]));
    assert_eq!(names(&cached, "node"), ["demo"]);
    assert!(cached.contains("node\tdemo\tcached-nar\t"));
    assert!(names(&cached, "source").is_empty());
    assert!(names(&cached, "builder").is_empty());
}

#[test]
fn invalid_options_platform_signatures_and_bytes_fail_closed() {
    let temp = Temp::new();
    for (flag, value, why) in [
        ("--system", "aarch64-linux", "platform mismatch"),
        ("--build-system", "aarch64-linux", "platform mismatch"),
        ("--package", "other", "package mismatch"),
        ("--index-key", "../absent", "local cache miss"),
    ] {
        rejected(temp.command(&[(flag, value)], &[]), why);
    }
    rejected(temp.command(&[], &["--flag", "other=1"]), "unknown flag");
    rejected(
        temp.command(&[], &["--flag", "checks=yes"]),
        "expected --flag",
    );
    rejected(
        temp.command(&[], &["--flag", "checks=0", "--flag", "checks=1"]),
        "repeated flag",
    );

    let mut signature = fs::read(fixture().join("recipe.sig")).unwrap();
    signature[0] ^= 1;
    fs::write(temp.0.join("bad.sig"), signature).unwrap();
    rejected(
        temp.command(&[("--recipe-signature", "bad.sig")], &[]),
        "recipe: invalid Ed25519 signature",
    );

    let recipe = fs::read_to_string(fixture().join("recipe.tsv")).unwrap();
    fs::write(
        temp.0.join("changed.tsv"),
        recipe.replace("--prepare", "--replace"),
    )
    .unwrap();
    rejected(
        temp.command(&[("--recipe", "changed.tsv")], &[]),
        "recipe: invalid Ed25519 signature",
    );

    let other_key = fixture().join("index.pub");
    rejected(
        temp.command(&[("--recipe-key", other_key.to_str().unwrap())], &[]),
        "recipe: invalid Ed25519 signature",
    );
    let other_signature = fixture().join("recipe.sig");
    rejected(
        temp.command(
            &[("--index-signature", other_signature.to_str().unwrap())],
            &[],
        ),
        "index: invalid Ed25519 signature",
    );

    // A genuine signed catalogue with the same revision cannot substitute for
    // the particular index bytes that the recipe publisher authorized.
    let repo = Path::new(env!("CARGO_MANIFEST_DIR"));
    let other_index = repo.join("catalog/small.tsv");
    let other_key = repo.join("tests/fixtures/demo.pub");
    let other_sig = repo.join("tests/fixtures/demo.sig");
    rejected(
        temp.command(
            &[
                ("--index", other_index.to_str().unwrap()),
                ("--index-key", other_key.to_str().unwrap()),
                ("--index-signature", other_sig.to_str().unwrap()),
            ],
            &[],
        ),
        "recipe does not match signed index",
    );

    let input = temp.0.join("inputs").join(SOURCE);
    fs::write(&input, b"wrong source").unwrap();
    rejected(
        temp.command(&[], &[]),
        "recipe input hash or length mismatch",
    );
    fs::remove_file(&input).unwrap();
    symlink("dangling", &input).unwrap();
    rejected(temp.command(&[], &[]), "expected regular file");
    fs::remove_file(input).unwrap();
    let base = temp.0.join("inputs").join(BASE_NAR);
    fs::write(&base, b"wrong size").unwrap();
    rejected(temp.command(&[], &[]), "NAR size mismatch");
    fs::write(&base, [0; 152]).unwrap();
    rejected(
        temp.command(&[], &[]),
        "recipe input hash or length mismatch",
    );
}

#[test]
fn verifies_only_the_authenticated_root_output_read_only() {
    let temp = Temp::new();
    let command = |extra: &[&str]| temp.command(&[], extra);
    rejected(command(&["--verify-output"]), "local cache miss");
    rejected(
        command(&["--verify-output", "--verify-output"]),
        "repeated option",
    );
    rejected(
        temp.command(&[("--system", "aarch64-linux")], &["--verify-output"]),
        "platform mismatch",
    );

    let nar = fs::read(fixture().join("root.nar")).unwrap();
    let output = temp.0.join("inputs").join(ROOT_NAR);
    fs::write(&output, &nar).unwrap();
    // Output verification requires the root archive alone.
    for name in [BASE_NAR, SOURCE] {
        fs::remove_file(temp.0.join("inputs").join(name)).unwrap();
    }
    let digest = ROOT_NAR.strip_suffix(".nar").unwrap();
    assert_eq!(
        success(command(&["--verify-output", "--flag", "checks=1"])),
        format!("verified-output\tdemo\t/nix/store/44444444444444444444444444444444-plan-demo-demo\tsha256:{digest}\t{}\n", nar.len()),
    );
    assert_eq!(temp.0.read_dir().unwrap().count(), 1);
    assert_eq!(temp.0.join("inputs").read_dir().unwrap().count(), 1);
    assert_eq!(fs::read(&output).unwrap(), nar);

    fs::write(&output, [0; 8]).unwrap();
    rejected(command(&["--verify-output"]), "output NAR size mismatch");
    fs::write(&output, vec![0; nar.len()]).unwrap();
    rejected(
        command(&["--verify-output"]),
        "output NAR hash or size mismatch",
    );
    fs::remove_file(&output).unwrap();
    symlink(fixture().join("root.nar"), &output).unwrap();
    rejected(command(&["--verify-output"]), "expected regular file");
}

#[test]
fn packs_fixture_byte_for_byte_with_empty_inputs() {
    // Creating the link before bin also checks ordering independent of readdir.
    let temp = Temp::new();
    let tree = temp.0.join("tree");
    fs::create_dir(&tree).unwrap();
    let link = "/nix/store/11111111111111111111111111111111-plan-demo-helper/bin/fixture";
    symlink(link, tree.join("link")).unwrap();
    fs::create_dir(tree.join("bin")).unwrap();
    let program = concat!(
        "#!/nix/store/00000000000000000000000000000000-plan-demo-base/bin/busybox sh\n",
        "# fixture output /nix/store/44444444444444444444444444444444-plan-demo-demo\n",
    );
    let file = tree.join("bin/demo");
    fs::write(&file, program).unwrap();
    fs::set_permissions(&file, fs::Permissions::from_mode(0o700)).unwrap();
    let inputs = temp.0.join("inputs");
    for name in [BASE_NAR, SOURCE] {
        fs::remove_file(inputs.join(name)).unwrap();
    }

    let out = temp.command(&[], &["--pack-output", "tree/", "--flag", "checks=1"]);
    assert!(out.status.success() && out.stderr.is_empty(), "{out:?}");
    assert_eq!(out.stdout, include_bytes!("fixtures/source-plan/root.nar"));
    assert_eq!(fs::read(&file).unwrap(), program.as_bytes());
    assert_eq!(
        fs::metadata(&file).unwrap().permissions().mode() & 0o777,
        0o700
    );
    assert_eq!(fs::read_link(tree.join("link")).unwrap(), Path::new(link));
    assert_eq!(tree.read_dir().unwrap().count(), 2);
    assert_eq!(tree.join("bin").read_dir().unwrap().count(), 1);
    assert_eq!(inputs.read_dir().unwrap().count(), 0);
    assert_eq!(temp.0.read_dir().unwrap().count(), 2);

    // Keep length and mode unchanged, so the authenticated hash must fail.
    fs::write(&file, program.replace("# fixture", "# changed")).unwrap();
    rejected(
        temp.command(&[], &["--pack-output", "tree"]),
        "hash or size mismatch",
    );
    fs::OpenOptions::new()
        .write(true)
        .open(&file)
        .unwrap()
        .set_len(16 << 20)
        .unwrap();
    rejected(
        temp.command(&[], &["--pack-output", "tree"]),
        "exceeds signed NarSize",
    );
}

#[test]
fn rejects_pack_conflicts_unverified_inputs_and_unsupported_paths() {
    let temp = Temp::new();
    let command = |extra: &[&str]| temp.command(&[], extra);
    for args in [
        ["--pack-output", "tree", "--verify-output"],
        ["--verify-output", "--pack-output", "tree"],
    ] {
        rejected(command(&args), "cannot be combined");
    }
    rejected(
        command(&["--pack-output", "tree", "--pack-output", "tree"]),
        "repeated option",
    );
    rejected(command(&["--pack-output"]), "usage:");
    rejected(
        command(&["--pack-output", "absent", "--flag", "strict=1"]),
        "flag strict=1 requires checks=1",
    );
    for (flag, signature, reason) in [
        (
            "--recipe-signature",
            "index.sig",
            "recipe: invalid Ed25519 signature",
        ),
        (
            "--index-signature",
            "recipe.sig",
            "index: invalid Ed25519 signature",
        ),
    ] {
        let wrong = fixture().join(signature);
        rejected(
            temp.command(
                &[(flag, wrong.to_str().unwrap())],
                &["--pack-output", "absent"],
            ),
            reason,
        );
    }

    let tree = temp.0.join("tree");
    fs::create_dir(&tree).unwrap();
    symlink("tree", temp.0.join("alias")).unwrap();
    for path in ["alias/", "alias/child"] {
        rejected(
            command(&["--pack-output", path]),
            "expected a real output directory",
        );
    }
    fs::write(temp.0.join("file"), b"").unwrap();
    rejected(
        command(&["--pack-output", "file"]),
        "expected a real output directory",
    );

    let _socket = UnixListener::bind(tree.join("socket")).unwrap();
    rejected(
        command(&["--pack-output", "tree"]),
        "unsupported store object type",
    );
}
