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
        self.command_for(&["source-plan"], replacements, extra)
    }

    fn command_for(
        &self,
        prefix: &[&str],
        replacements: &[(&str, &str)],
        extra: &[&str],
    ) -> Output {
        self.configured(prefix, replacements, true)
            .args(extra)
            .output()
            .unwrap()
    }

    fn from_nith(&self, bytes: &[u8], replacements: &[(&str, &str)], extra: &[&str]) -> Output {
        let path = self.0.join("selection");
        fs::write(&path, bytes).unwrap();
        self.configured(&["source-plan", "--nith-stdin"], replacements, false)
            .args(extra)
            .stdin(fs::File::open(path).unwrap())
            .output()
            .unwrap()
    }

    fn configured(
        &self,
        prefix: &[&str],
        replacements: &[(&str, &str)],
        identity: bool,
    ) -> Command {
        let fixture = fixture();
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_nit"));
        cmd.env_clear()
            .env("PATH", "")
            .env("HOME", &self.0)
            .current_dir(&self.0);
        if prefix.first() == Some(&"source-profile") {
            cmd.env("NIT_COORDINATED", "1");
        }
        cmd.args(prefix);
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
            if !identity && matches!(option, "--build-system" | "--system" | "--package") {
                continue;
            }
            let replaced = replacements.iter().find(|&&(flag, _)| flag == option);
            let value = replaced.map_or(value.as_path(), |(_, value)| Path::new(value));
            cmd.arg(option).arg(value);
        }
        cmd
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

const OPTIONS_HEADER: &str = "nith-source-options-1\tplan-demo\tx86_64-linux\tx86_64-linux\t";

#[test]
fn explicit_nith_selection_matches_the_command_line() {
    let lab = Temp::new();
    for (records, flags) in [
        ("0\n", vec![]),
        ("1\nflag\tchecks\t0\n", vec!["--flag", "checks=0"]),
        ("1\nflag\tchecks\t1\n", vec!["--flag", "checks=1"]),
        (
            "2\nflag\tchecks\t1\nflag\tstrict\t1\n",
            vec!["--flag", "checks=1", "--flag", "strict=1"],
        ),
    ] {
        let choice = format!("{OPTIONS_HEADER}{records}");
        let plan = success(lab.from_nith(choice.as_bytes(), &[], &[]));
        assert_eq!(plan, success(lab.command(&[], &flags)));
    }
    assert_eq!(lab.0.read_dir().unwrap().count(), 2);
    assert_eq!(lab.0.join("inputs").read_dir().unwrap().count(), 2);
}

#[test]
fn nith_options_are_bounded_and_canonical() {
    let lab = Temp::new();
    let invalid = "invalid nith-source-options-1";
    for body in [
        "0",
        "00\n",
        "0\r\n",
        "1\n",
        "1\nflag\tchecks\ttrue\n",
        "0\nflag\tchecks\t0\n",
        "0\n\n",
        "1\nflag\t--foo\t0\n",
        "1\nflag\tchecks\t1\0\n",
        "1\nflag\tchecks\t1\t\n",
        "2\nflag\tchecks\t0\nflag\tchecks\t1\n",
        "2\nflag\tstrict\t1\nflag\tchecks\t1\n",
        "1\narg\t--recipe\t/path\n",
        "1\nflag\t../foo\t1\n",
    ] {
        let choice = format!("{OPTIONS_HEADER}{body}");
        rejected(lab.from_nith(choice.as_bytes(), &[], &[]), invalid);
    }
    for input in [
        b"".as_slice(),
        b"\xff\n",
        b"nith-source-options-1\n",
        b"nith-source-options-2\tplan-demo\tx86_64-linux\tx86_64-linux\t0\n",
        b"nith-source-options-1\t../p\tx86_64-linux\tx86_64-linux\t0\n",
        b"nith-source-options-1\tplan-demo\tx86_64-linux\tinvalid\t0\n",
    ] {
        rejected(lab.from_nith(input, &[], &[]), invalid);
    }
    let too_many = (0..17)
        .map(|i| format!("flag\tf{i:02}\t0\n"))
        .collect::<String>();
    rejected(
        lab.from_nith(
            format!("{OPTIONS_HEADER}17\n{too_many}").as_bytes(),
            &[],
            &[],
        ),
        invalid,
    );
    rejected(lab.from_nith(&[b'x'; 4097], &[], &[]), "4096 bytes");
}

#[test]
fn nith_options_cannot_override_trust_or_trigger_packing() {
    let lab = Temp::new();
    let valid = format!("{OPTIONS_HEADER}0\n");
    for extra in [
        &["--build-system", "x86_64-linux"][..],
        &["--system", "x86_64-linux"],
        &["--package", "plan-demo"],
        &["--flag", "checks=1"],
        &["--verify-output"],
        &["--pack-output", "tree"],
    ] {
        rejected(
            lab.from_nith(valid.as_bytes(), &[], extra),
            "for planning only",
        );
    }
    rejected(
        lab.from_nith(valid.as_bytes(), &[], &["--nith-stdin"]),
        "repeated option",
    );
    for (choice, reason) in [
        (
            valid.replace("plan-demo", "other"),
            "recipe package mismatch",
        ),
        (
            valid.replace("x86_64-linux", "aarch64-linux"),
            "recipe platform mismatch",
        ),
        (
            format!("{OPTIONS_HEADER}1\nflag\tunknown\t0\n"),
            "unknown flag unknown",
        ),
        (
            format!("{OPTIONS_HEADER}1\nflag\tstrict\t1\n"),
            "requires checks=1",
        ),
    ] {
        rejected(lab.from_nith(choice.as_bytes(), &[], &[]), reason);
    }
    for (option, wrong) in [
        ("--recipe-signature", "index.sig"),
        ("--index-signature", "recipe.sig"),
    ] {
        let path = fixture().join(wrong);
        rejected(
            lab.from_nith(valid.as_bytes(), &[(option, path.to_str().unwrap())], &[]),
            "invalid Ed25519 signature",
        );
    }
}

#[test]
fn component_commands_require_an_explicit_mode_and_matching_recipe() {
    let lab = Temp::new();
    let valid = format!("{OPTIONS_HEADER}0\n");
    for (extra, why) in [
        (&["--print-lock"][..], "component recipe is required"),
        (&["--print-lock", "--print-lock"], "repeated option"),
        (&["--binary", "plan-demo"], "lock selection requires"),
        (&["--component-output", "header"], "requires output"),
        (
            &["--verify-output", "--component-output", "header"],
            "for planning only",
        ),
    ] {
        rejected(lab.from_nith(valid.as_bytes(), &[], extra), why);
    }
    for (extra, why) in [
        (&["--print-lock"][..], "lock selection requires"),
        (
            &["--component-output", "header", "--verify-output"],
            "unknown output component",
        ),
        (
            &["--component-output", "header", "--pack-output", "tree"],
            "unknown output component",
        ),
        (
            &[
                "--component-output",
                "header",
                "--component-output",
                "other",
            ],
            "repeated option",
        ),
        (
            &[
                "--component-output",
                "header",
                "--verify-output",
                "--flag",
                "checks=0",
            ],
            "cannot be combined",
        ),
    ] {
        rejected(lab.command(&[], extra), why);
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
    let lock = success(temp.command(&[], &["--print-build-lock", "--flag", "checks=1"]));
    fs::write(temp.0.join("build.lock"), &lock).unwrap();
    let mut args = vec![
        "--require-build-lock",
        "build.lock",
        "--pack-output",
        "tree",
    ];
    rejected(temp.command(&[], &args), "build lock mismatch");
    args.extend(["--flag", "checks=1"]);
    let checked = temp.command(&[], &args);
    assert!(checked.status.success() && checked.stderr.is_empty());
    assert_eq!(checked.stdout, out.stdout);
    assert_eq!(fs::read_to_string(temp.0.join("build.lock")).unwrap(), lock);
    fs::remove_file(temp.0.join("build.lock")).unwrap();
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

#[cfg(feature = "source-image")]
mod images {
    use super::*;
    use std::os::unix::fs::DirBuilderExt;

    const BASE: &str = "00000000000000000000000000000000-plan-demo-base";
    const HELPER: &str = "11111111111111111111111111111111-plan-demo-helper";
    const ROOT: &str = "44444444444444444444444444444444-plan-demo-demo";

    fn command(temp: &Temp, prefix: &[&str], extra: &[&str]) -> Output {
        let fixture = fixture();
        let recipe = fixture.join("image-recipe.tsv");
        let key = fixture.join("image-recipe.pub");
        let signature = fixture.join("image-recipe.sig");
        temp.command_for(
            prefix,
            &[
                ("--recipe", recipe.to_str().unwrap()),
                ("--recipe-key", key.to_str().unwrap()),
                ("--recipe-signature", signature.to_str().unwrap()),
            ],
            extra,
        )
    }

    fn manage(temp: &Temp, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_nit"))
            .env_clear()
            .current_dir(&temp.0)
            .args(args)
            .output()
            .unwrap()
    }

    fn create(temp: &Temp, empty: bool) -> Output {
        let mut args = vec!["source-image"];
        if empty {
            args.push("--empty");
        }
        args.extend(["--root", "private/image"]);
        command(temp, &args, &[])
    }

    fn verify(temp: &Temp) -> Output {
        command(temp, &["source-verify", "--root", "private/image"], &[])
    }

    fn setup() -> Temp {
        let temp = Temp::new();
        fs::DirBuilder::new()
            .mode(0o700)
            .create(temp.0.join("private"))
            .unwrap();
        fs::copy(
            fixture().join("root.nar"),
            temp.0.join("inputs").join(ROOT_NAR),
        )
        .unwrap();
        temp
    }

    #[test]
    fn materializes_runtime_only_and_verifies_after_profile_changes() {
        let temp = setup();
        let root = temp.0.join("private/image");
        assert!(success(create(&temp, false)).contains("installed 3 store paths"));
        assert_eq!(root.join("nix/store").read_dir().unwrap().count(), 3);
        assert!(root.join("nix/store").join(BASE).is_file());
        assert!(root.join("nix/store").join(HELPER).is_file());
        let target = format!("/nix/store/{ROOT}/bin/demo");
        assert_eq!(
            fs::read_link(root.join("profiles/1/bin/demo")).unwrap(),
            Path::new(&target)
        );
        rejected(create(&temp, false), "root must be new");
        for name in [ROOT_NAR, BASE_NAR, SOURCE] {
            fs::remove_file(temp.0.join("inputs").join(name)).unwrap();
        }
        assert_eq!(
            success(verify(&temp)),
            "generation 1 verified, 3 store paths\n"
        );
        assert_eq!(
            success(manage(&temp, &["generations", "--root", "private/image"])),
            "1\t0\tactive\tplan-demo\n"
        );
        success(manage(
            &temp,
            &["remove", "--root", "private/image", "plan-demo"],
        ));
        assert_eq!(
            success(verify(&temp)),
            "generation 2 verified, 3 store paths\n"
        );
        let helper = root.join("nix/store").join(HELPER);
        let original = fs::read(&helper).unwrap();
        let mut changed = original.clone();
        changed[0] ^= 1;
        fs::write(&helper, &changed).unwrap();
        rejected(verify(&temp), "output NAR hash or size mismatch");
        fs::write(&helper, &original).unwrap();
        success(manage(&temp, &["rollback", "--root", "private/image"]));
        assert_eq!(
            success(verify(&temp)),
            "generation 1 verified, 3 store paths\n"
        );
        success(manage(&temp, &["switch", "--root", "private/image", "2"]));
        assert_eq!(
            success(verify(&temp)),
            "generation 2 verified, 3 store paths\n"
        );

        let extra = root.join("nix/store/unexpected");
        fs::write(&extra, b"").unwrap();
        rejected(verify(&temp), "unexpected objects");
        fs::remove_file(extra).unwrap();
        let link = root.join("profiles/1/bin/demo");
        fs::remove_file(&link).unwrap();
        symlink("/outside", link).unwrap();
        rejected(verify(&temp), "incorrect executable link");
    }

    #[test]
    fn empty_initial_profile_keeps_signed_origin_and_runtime_closure() {
        let temp = setup();
        success(create(&temp, true));
        let root = temp.0.join("private/image");
        assert!(fs::read_to_string(root.join(".nit-origin.lock"))
            .unwrap()
            .contains("plan-demo"));
        assert!(fs::read_to_string(root.join("profiles/1/nit.lock"))
            .unwrap()
            .ends_with("\t0\n"));
        assert_eq!(fs::read(root.join("profiles/1/paths")).unwrap(), b"");
        assert_eq!(
            success(verify(&temp)),
            "generation 1 verified, 3 store paths\n"
        );
        assert_eq!(
            success(manage(&temp, &["generations", "--root", "private/image"])),
            "1\t0\tactive\t\n"
        );
    }

    #[test]
    fn source_profile_selects_only_authenticated_locks_and_reverifies_before_switch() {
        let temp = setup();
        success(create(&temp, true));
        let root = temp.0.join("private/image");
        fs::copy(root.join(".nit-origin.lock"), temp.0.join("full.lock")).unwrap();
        fs::copy(root.join("profiles/1/nit.lock"), temp.0.join("empty.lock")).unwrap();
        let profile = |operation: &[&str]| {
            let tail = std::iter::once("--")
                .chain(operation.iter().copied())
                .collect::<Vec<_>>();
            command(&temp, &["source-profile", "--root", "private/image"], &tail)
        };
        let generation = || fs::read_link(root.join("profile")).unwrap();

        // Do not touch the paths that a prior interrupted writer reserved.
        let leftover = root.join(".nit-profile");
        fs::create_dir(&leftover).unwrap();
        fs::write(leftover.join("partial"), b"previous").unwrap();
        let pending = root.join(".nit-switch");
        symlink("profiles/1", &pending).unwrap();

        assert_eq!(success(profile(&["plan", "full.lock"])), "+ plan-demo\n");
        assert_eq!(generation(), Path::new("profiles/1"));
        assert_eq!(
            success(profile(&["select", "full.lock"])),
            "generation 2 active, 0 new store paths\n"
        );
        assert_eq!(
            success(profile(&["verify"])),
            "generation 2 verified, 3 store paths\n"
        );
        assert_eq!(
            success(profile(&["select", "full.lock"])),
            "generation 2 unchanged\n"
        );
        assert_eq!(success(profile(&["plan", "empty.lock"])), "- plan-demo\n");
        assert_eq!(
            success(profile(&["select", "empty.lock"])),
            "generation 3 active, 0 new store paths\n"
        );
        assert_eq!(generation(), Path::new("profiles/3"));
        assert_eq!(success(profile(&["switch", "2"])), "generation 2 active\n");

        let full = fs::read_to_string(temp.0.join("full.lock")).unwrap();
        fs::write(
            temp.0.join("other.lock"),
            full.replace("plan-demo\t", "other\t"),
        )
        .unwrap();
        rejected(profile(&["select", "other.lock"]), "lock must match");
        rejected(profile(&["switch", "9"]), "no such generation");
        assert_eq!(generation(), Path::new("profiles/2"));

        let item = root.join("nix/store").join(HELPER);
        let mut contents = fs::read(&item).unwrap();
        contents[0] ^= 1;
        fs::write(&item, contents).unwrap();
        rejected(
            profile(&["switch", "1"]),
            "output NAR hash or size mismatch",
        );
        rejected(
            profile(&["select", "empty.lock"]),
            "output NAR hash or size mismatch",
        );
        assert_eq!(generation(), Path::new("profiles/2"));
        assert_eq!(root.join("profiles").read_dir().unwrap().count(), 3);
        assert_eq!(fs::read(leftover.join("partial")).unwrap(), b"previous");
        assert_eq!(fs::read_link(pending).unwrap(), Path::new("profiles/1"));
    }

    #[test]
    fn invalid_runtime_archive_or_parent_never_publishes_an_image() {
        let temp = setup();
        let private = temp.0.join("private");
        let output = temp.0.join("inputs").join(ROOT_NAR);
        let mut changed = fs::read(&output).unwrap();
        changed[0] ^= 1;
        fs::write(&output, &changed).unwrap();
        rejected(create(&temp, false), "output NAR hash or size mismatch");
        assert_eq!(private.read_dir().unwrap().count(), 0);
        fs::remove_file(output).unwrap();
        rejected(create(&temp, false), "local cache miss");
        assert_eq!(private.read_dir().unwrap().count(), 0);
        fs::set_permissions(&private, fs::Permissions::from_mode(0o755)).unwrap();
        rejected(create(&temp, false), "image parent must be private");
        symlink("private", temp.0.join("alias")).unwrap();
        rejected(
            command(&temp, &["source-image", "--root", "alias/image"], &[]),
            "expected a real image directory",
        );
        fs::set_permissions(private, fs::Permissions::from_mode(0o700)).unwrap();
        rejected(
            temp.command_for(&["source-image", "--root", "private/image"], &[], &[]),
            "recipe without flags or conditions",
        );
        rejected(
            command(
                &temp,
                &["source-image", "--root", "private/image"],
                &["--flag", "checks=1"],
            ),
            "usage:",
        );
    }

    #[test]
    fn mixed_options_require_a_pair_and_a_distinct_name_in_the_same_index() {
        let temp = setup();
        let root = temp.0.join("private");
        for (extra, expected) in [
            (&["--cache", "unused"][..], "usage:"),
            (&["--binary", "ripgrep"][..], "usage:"),
            (
                &["--cache", "unused", "--binary", "absent"][..],
                "package absent",
            ),
            (
                &["--binary", "plan-demo", "--cache", "unused"][..],
                "duplicate package",
            ),
            (
                &["--binary", "ripgrep", "--cache", "unused", "--binary", "fd"][..],
                "repeated option --binary",
            ),
        ] {
            rejected(
                command(&temp, &["source-image", "--root", "private/image"], extra),
                expected,
            );
            assert_eq!(root.read_dir().unwrap().count(), 0);
        }
    }
}

#[test]
fn build_locks_are_canonical_and_independent_of_cached_nodes() {
    let temp = Temp::new();
    let create = ["--print-build-lock"];
    let require = ["--require-build-lock", "build.lock"];
    let lock = success(temp.command(&[], &create));
    assert!(lock.starts_with("nit-build-lock-v1\t"));
    assert!(lock.contains("\nflag\tchecks\t0\nflag\tstrict\t0\n"));
    assert_eq!(names(&lock, "node"), ["base", "helper", "demo"]);
    assert_eq!(names(&lock, "dep"), ["base", "base", "helper"]);
    assert_eq!(
        names(&lock, "arg"),
        ["--prepare", "--build", "--skip-checks"]
    );
    assert_eq!(names(&lock, "source").len(), 1);
    assert_eq!(names(&lock, "patch").len(), 1);
    assert_eq!(
        lock,
        success(temp.command(&[], &["--flag", "checks=0", create[0]]))
    );
    let nith = format!("{OPTIONS_HEADER}0\n");
    assert_eq!(lock, success(temp.from_nith(nith.as_bytes(), &[], &create)));
    fs::write(temp.0.join("build.lock"), &lock).unwrap();
    let uncached = success(temp.command(&[], &[]));
    assert_eq!(
        uncached,
        success(temp.from_nith(nith.as_bytes(), &[], &require))
    );
    fs::create_dir(temp.0.join("empty")).unwrap();
    assert_eq!(
        lock,
        success(temp.command(&[("--inputs", "empty")], &create))
    );
    let root = temp.0.join("inputs").join(ROOT_NAR);
    fs::copy(fixture().join("root.nar"), &root).unwrap();
    assert_eq!(lock, success(temp.command(&[], &create)));
    let cached = success(temp.command(&[], &require));
    assert_ne!(uncached, cached);
    assert_eq!(names(&cached, "node"), ["demo"]);
    let verify = success(temp.command(&[], &["--verify-output"]));
    assert_eq!(
        verify,
        success(temp.command(&[], &[require[0], require[1], "--verify-output"]))
    );

    let changed = success(temp.command(&[], &["--flag", "checks=1", create[0]]));
    assert_ne!(lock, changed);
    assert_eq!(names(&lock, "root"), names(&changed, "root"));
    assert_eq!(names(&lock, "selection"), names(&changed, "selection"));
    assert_eq!(
        names(&changed, "node"),
        ["base", "helper", "runner", "demo"]
    );
    rejected(
        temp.command(&[], &[require[0], require[1], "--flag", "checks=1"]),
        "build lock mismatch",
    );
    rejected(
        temp.command(&[], &[create[0], "--flag", "strict=1"]),
        "requires checks=1",
    );
    // A valid lock must never replace a fresh check of the actual bytes.
    fs::write(root, b"incomplete").unwrap();
    rejected(temp.command(&[], &require), "NAR size mismatch");
    rejected(
        temp.command(&[], &[require[0], require[1], "--verify-output"]),
        "NAR size mismatch",
    );
}

#[test]
fn build_lock_is_only_a_constraint_on_authenticated_inputs() {
    let temp = Temp::new();
    let lock = success(temp.command(&[], &["--print-build-lock"]));
    let path = temp.0.join("build.lock");
    let required = ["--require-build-lock", "build.lock"];
    fs::write(&path, &lock).unwrap();
    let recipe = fixture().join("image-recipe.tsv");
    let key = fixture().join("image-recipe.pub");
    let signature = fixture().join("image-recipe.sig");
    let alternate = [
        ("--recipe", recipe.to_str().unwrap()),
        ("--recipe-key", key.to_str().unwrap()),
        ("--recipe-signature", signature.to_str().unwrap()),
    ];
    let changed = success(temp.command(&alternate, &["--print-build-lock"]));
    assert_eq!(names(&lock, "selection"), names(&changed, "selection"));
    assert_eq!(names(&lock, "keys"), names(&changed, "keys")); // shared index signer
    let signer = |s: &str| {
        s.lines()
            .nth(1)
            .unwrap()
            .split('\t')
            .nth(2)
            .unwrap()
            .to_owned()
    };
    assert_ne!(signer(&lock), signer(&changed));
    assert_ne!(lock.lines().next(), changed.lines().next());
    rejected(temp.command(&alternate, &required), "build lock mismatch");
    rejected(
        temp.command(&alternate[2..], &required),
        "invalid Ed25519 signature",
    );
    for altered in [
        format!("{lock}\n"),
        lock.trim_end_matches('\n').to_owned(),
        lock.replacen("checks\t0", "checks\t1", 1),
        String::new(),
    ] {
        fs::write(&path, altered).unwrap();
        rejected(temp.command(&[], &required), "build lock mismatch");
    }
    fs::write(&path, vec![b'x'; 262145]).unwrap();
    rejected(temp.command(&[], &required), "invalid input type or length");
    fs::write(&path, lock).unwrap();
    symlink("build.lock", temp.0.join("lock-link")).unwrap();
    rejected(
        temp.command(&[], &["--require-build-lock", "lock-link"]),
        "expected regular file",
    );
    for options in [
        &["--print-build-lock", "--print-build-lock"][..],
        &[
            "--require-build-lock",
            "build.lock",
            "--require-build-lock",
            "other",
        ],
        &["--print-build-lock", "--require-build-lock", "build.lock"],
        &["--print-build-lock", "--print-lock"],
        &["--print-build-lock", "--verify-output"],
        &["--print-build-lock", "--pack-output", "tree"],
        &["--require-build-lock"],
    ] {
        let out = temp.command(&[], options);
        assert!(
            out.status.code() == Some(2) && out.stdout.is_empty(),
            "{out:?}"
        );
    }
}

#[test]
fn transfer_inventory_needs_only_reachable_inputs_and_binds_the_build_lock() {
    let lab = Temp::new();
    let cache = lab.0.join("inputs");
    let selection = ["--print-inputs"];
    rejected(lab.command(&[], &selection), "patch for demo");
    fs::remove_file(cache.join(BASE_NAR)).unwrap();
    rejected(lab.command(&[], &selection), "cached NAR for base");
    fs::copy(
        fixture().join("inputs").join(BASE_NAR),
        cache.join(BASE_NAR),
    )
    .unwrap();
    fs::remove_file(cache.join(SOURCE)).unwrap();
    rejected(lab.command(&[], &selection), "source for demo");
    let lock = success(lab.command(&[], &["--print-build-lock"]));
    fs::write(lab.0.join("pinned.lock"), &lock).unwrap();

    // A cached root is sufficient. Neither the missing sources nor garbage
    // under an unrelated key should be opened or exported in this case.
    fs::copy(fixture().join("root.nar"), cache.join(ROOT_NAR)).unwrap();
    fs::write(cache.join(BASE_NAR), b"unused").unwrap();
    symlink("ignored", cache.join("unrelated")).unwrap();
    let report = success(lab.command(&[], &selection));
    let mut lines = report.lines();
    let fields: Vec<_> = lines.next().unwrap().split('\t').collect();
    assert_eq!(fields[0], "nit-source-inputs-v1");
    assert!(fields[1].starts_with("sha256:"));
    assert_eq!(fields[1].len(), 59);
    assert_eq!(&fields[2..], ["1", "888"]);
    assert_eq!(
        lines.collect::<Vec<_>>(),
        [format!("file\t{ROOT_NAR}\t888")]
    );
    let pinned = ["--require-build-lock", "pinned.lock", "--print-inputs"];
    assert_eq!(report, success(lab.command(&[], &pinned)));
    let nith = format!("{OPTIONS_HEADER}1\nflag\tchecks\t0\n");
    assert_eq!(
        report,
        success(lab.from_nith(nith.as_bytes(), &[], &pinned))
    );
    let other = success(lab.command(&[], &["--flag", "checks=1", "--print-inputs"]));
    assert_ne!(other, report);
    assert_eq!(other.lines().nth(1), report.lines().nth(1));
    rejected(
        lab.command(
            &[],
            &[
                "--print-inputs",
                "--flag",
                "checks=1",
                "--require-build-lock",
                "pinned.lock",
            ],
        ),
        "build lock mismatch",
    );
    assert_eq!(fs::read_to_string(lab.0.join("pinned.lock")).unwrap(), lock);
    fs::write(cache.join(ROOT_NAR), [b'x'; 888]).unwrap();
    rejected(lab.command(&[], &selection), "hash or length mismatch");
    fs::remove_file(cache.join(ROOT_NAR)).unwrap();
    symlink(fixture().join("root.nar"), cache.join(ROOT_NAR)).unwrap();
    let out = lab.command(&[], &selection);
    assert_eq!(out.status.code(), Some(2));
    assert!(out.stdout.is_empty());
}

#[test]
fn transfer_inventory_has_a_single_output_mode() {
    let lab = Temp::new();
    for extra in [
        vec!["--print-inputs"],
        vec!["--print-lock"],
        vec!["--print-build-lock"],
        vec!["--verify-output"],
        vec!["--pack-output", "tree"],
        vec!["--component-output", "header"],
    ] {
        let mut flags = vec!["--print-inputs"];
        flags.extend(extra);
        rejected(lab.command(&[], &flags), "--print-inputs");
    }
    rejected(
        lab.command(&[("--system", "aarch64-linux")], &["--print-inputs"]),
        "platform mismatch",
    );
    assert!(!lab.0.join("tree").exists());
}

#[cfg(feature = "source-image")]
mod staging {
    use super::*;

    fn pin(temp: &Temp) -> String {
        let lock = success(temp.command(&[], &["--print-build-lock"]));
        fs::write(temp.0.join("build.lock"), &lock).unwrap();
        lock
    }

    fn cache_root(temp: &Temp) {
        fs::copy(
            fixture().join("root.nar"),
            temp.0.join("inputs").join(ROOT_NAR),
        )
        .unwrap();
    }

    fn arguments<'a>(node: &'a str, dest: &'a str) -> [&'a str; 5] {
        [
            "--require-build-lock",
            "build.lock",
            "--stage-input",
            node,
            dest,
        ]
    }

    fn reject_build(temp: &Temp, args: &[&str], why: &str) {
        let entries = || {
            temp.0
                .read_dir()
                .unwrap()
                .map(|entry| entry.unwrap().file_name())
                .collect::<BTreeSet<_>>()
        };
        let before = entries();
        rejected(temp.command(&[], args), why);
        assert_eq!(entries(), before, "unexpected staging entries for {args:?}");
    }

    #[test]
    fn stage_build_requires_one_locked_staging_mode() {
        let temp = Temp::new();
        let stage = ["--stage-build", "helper", "stage"];
        reject_build(&temp, &stage, "requires --require-build-lock");
        let mut locked = vec!["--require-build-lock", "build.lock"];
        locked.extend(stage);
        reject_build(&temp, &locked, "cannot read build lock");
        pin(&temp);

        for extra in [
            &["--print-inputs"][..],
            &["--print-lock"],
            &["--print-build-lock"],
            &["--verify-output"],
            &["--pack-output", "tree"],
            &["--component-output", "header"],
            &["--stage-build", "demo", "second"],
        ] {
            let mut combined = locked.clone();
            combined.extend(extra);
            reject_build(&temp, &combined, "--stage-build");
        }
        let input = ["--stage-input", "base", "second"];
        for (first, second) in [(stage, input), (input, stage)] {
            let mut combined = vec!["--require-build-lock", "build.lock"];
            combined.extend(first);
            combined.extend(second);
            reject_build(&temp, &combined, "--stage-build");
        }
    }

    #[test]
    fn stage_build_checks_reachability_and_dependencies_before_inventory() {
        let temp = Temp::new();
        let lock = pin(&temp);
        let stage = |node| {
            [
                "--require-build-lock",
                "build.lock",
                "--stage-build",
                node,
                "stage",
            ]
        };
        let mut changed = stage("helper").to_vec();
        changed.extend(["--flag", "checks=1"]);
        reject_build(&temp, &changed, "build lock mismatch");

        // The signed demo needs a patch absent from this fixture. A request
        // for an inactive node or a blocked job should explain that first.
        for node in ["unknown", "runner", "strict"] {
            reject_build(&temp, &stage(node), "not reached");
        }
        reject_build(&temp, &stage("base"), "already cached");
        reject_build(&temp, &stage("demo"), "requires cached dependency");
        reject_build(
            &temp,
            &stage("helper"),
            "incomplete offline inputs: patch for demo",
        );

        let inputs = temp.0.join("inputs");
        fs::remove_file(inputs.join(BASE_NAR)).unwrap();
        reject_build(&temp, &stage("helper"), "requires cached dependency");
        let source = inputs.join(SOURCE);
        fs::write(&source, [b'x'; 40]).unwrap();
        reject_build(
            &temp,
            &stage("helper"),
            "recipe input hash or length mismatch",
        );
        cache_root(&temp);
        // A cached root hides even a buildable dependency. Neither the
        // corrupt source nor the removed base is part of this plan anymore.
        reject_build(&temp, &stage("helper"), "not reached");
        reject_build(&temp, &stage("demo"), "already cached");
        assert_eq!(fs::read_to_string(temp.0.join("build.lock")).unwrap(), lock);
        assert_eq!(fs::read(source).unwrap(), [b'x'; 40]);
    }

    #[test]
    fn extracts_selected_nar_with_explicit_or_nith_selection() {
        let temp = Temp::new();
        let lock = pin(&temp);
        cache_root(&temp);
        // Missing and corrupt dependencies of a cached root are unreachable.
        fs::remove_file(temp.0.join("inputs").join(SOURCE)).unwrap();
        fs::write(temp.0.join("inputs").join(BASE_NAR), b"hidden").unwrap();
        assert_eq!(success(temp.command(&[], &arguments("demo", "stage"))), "");
        assert_eq!(
            success(temp.from_nith(
                format!("{OPTIONS_HEADER}1\nflag\tchecks\t0\n").as_bytes(),
                &[],
                &arguments("demo", "nith-stage"),
            )),
            ""
        );

        for dir in ["stage", "nith-stage"] {
            let path = temp.0.join(dir);
            assert_eq!(
                fs::metadata(&path).unwrap().permissions().mode() & 0o777,
                0o700
            );
            assert_eq!(path.read_dir().unwrap().count(), 1);
            let pack = temp.command(&[], &["--pack-output", &format!("{dir}/object")]);
            assert!(pack.status.success() && pack.stderr.is_empty(), "{pack:?}");
            assert_eq!(pack.stdout, include_bytes!("fixtures/source-plan/root.nar"));
        }
        assert_eq!(fs::read_to_string(temp.0.join("build.lock")).unwrap(), lock);
        assert_eq!(
            fs::read(temp.0.join("inputs").join(BASE_NAR)).unwrap(),
            b"hidden"
        );
    }

    #[test]
    fn requires_a_matching_lock_and_complete_current_inputs() {
        let temp = Temp::new();
        let stage = arguments("base", "stage");
        rejected(temp.command(&[], &stage), "cannot read build lock");
        let lock = pin(&temp);
        // The requested NAR is present, but some required inputs are absent.
        rejected(
            temp.command(&[], &stage),
            "incomplete offline inputs: patch for demo",
        );
        let source = temp.0.join("inputs").join(SOURCE);
        fs::write(&source, [b'x'; 40]).unwrap();
        rejected(
            temp.command(&[], &stage),
            "recipe input hash or length mismatch",
        );

        cache_root(&temp);
        for id in [
            "base",
            "runner",
            "unknown",
            ROOT_NAR.trim_end_matches(".nar"),
        ] {
            rejected(temp.command(&[], &arguments(id, "stage")), "is not reached");
        }
        let mut stage = arguments("demo", "stage").to_vec();
        stage.extend(["--flag", "checks=1"]);
        rejected(temp.command(&[], &stage), "build lock mismatch");
        stage.truncate(5);
        fs::write(temp.0.join("build.lock"), &lock[..lock.len() - 1]).unwrap();
        rejected(temp.command(&[], &stage), "build lock mismatch");
        fs::write(temp.0.join("build.lock"), lock).unwrap();

        let root = temp.0.join("inputs").join(ROOT_NAR);
        fs::write(&root, [b'x'; 888]).unwrap();
        rejected(
            temp.command(&[], &stage),
            "recipe input hash or length mismatch",
        );
        fs::remove_file(&root).unwrap();
        symlink(fixture().join("root.nar"), root).unwrap();
        rejected(temp.command(&[], &stage), "expected regular file");
        assert!(!temp.0.join("stage").exists());
    }

    #[test]
    fn rejects_other_output_modes_and_unsafe_destinations() {
        let temp = Temp::new();
        pin(&temp);
        cache_root(&temp);
        rejected(
            temp.command(&[], &["--stage-input", "demo", "stage"]),
            "requires --require-build-lock",
        );
        let args = arguments("demo", "stage");
        for extra in [
            &["--print-inputs"][..],
            &["--print-lock"],
            &["--print-build-lock"],
            &["--verify-output"],
            &["--pack-output", "tree"],
            &["--component-output", "header"],
            &["--stage-input", "demo", "second"],
        ] {
            let mut combined = args.to_vec();
            combined.extend(extra);
            rejected(temp.command(&[], &combined), "--stage-input");
        }
        assert!(!temp.0.join("stage").exists());

        let real = temp.0.join("real");
        fs::create_dir(&real).unwrap();
        symlink("real", temp.0.join("linked-parent")).unwrap();
        rejected(
            temp.command(&[], &arguments("demo", "linked-parent/stage")),
            "expected a real staging parent directory",
        );
        symlink("real/absent", temp.0.join("linked-leaf")).unwrap();
        rejected(
            temp.command(&[], &arguments("demo", "linked-leaf/")),
            "File exists",
        );
        assert_eq!(
            fs::read_link(temp.0.join("linked-leaf")).unwrap(),
            Path::new("real/absent")
        );
        assert_eq!(real.read_dir().unwrap().count(), 0);

        fs::create_dir(temp.0.join("stage")).unwrap();
        rejected(temp.command(&[], &args), "File exists");
        assert_eq!(temp.0.join("stage").read_dir().unwrap().count(), 0);
        fs::write(temp.0.join("stage/object"), b"keep").unwrap();
        rejected(temp.command(&[], &args), "File exists");
        assert_eq!(fs::read(temp.0.join("stage/object")).unwrap(), b"keep");
        fs::set_permissions(&real, fs::Permissions::from_mode(0o777)).unwrap();
        rejected(
            temp.command(&[], &arguments("demo", "real/stage")),
            "staging parent permits entry replacement",
        );
        assert_eq!(real.read_dir().unwrap().count(), 0);
    }
}
