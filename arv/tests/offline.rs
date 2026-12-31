use std::process::{Command, Output};
const INDEX: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/catalog/small.tsv");

fn nit(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_nit"))
        .args(args)
        .env_clear()
        .env("PATH", "")
        .output()
        .unwrap()
}

#[test]
fn search_and_show_for_each_system() {
    for sys in ["aarch64-linux", "x86_64-linux"] {
        let search = nit(&["search", "--index", INDEX, "--system", sys, "grep"]);
        assert!(search.status.success());
        assert_eq!(search.stdout, b"ripgrep\t15.2.0\n");
        let show = nit(&["show", "--system", sys, "--index", INDEX, "ripgrep"]);
        assert!(show.status.success());
        let details = String::from_utf8(show.stdout).unwrap();
        let data = include_str!("../catalog/small.tsv");
        let row = data
            .lines()
            .find(|line| line.starts_with(&format!("{sys}\tripgrep\t")))
            .unwrap();
        let path = row.rsplit_once('\t').unwrap().1;
        assert!(details.contains(&format!("system: {sys}\n")));
        assert!(details.contains(&format!("path: {path}\n")));
        assert!(details.contains("nixpkgs: 1fbe61b5b2777efca71359c92e61e1a638760997\n"));
    }
}

#[test]
fn missing_matches_are_not_invocation_errors() {
    for cmd in ["show", "search"] {
        let q = if cmd == "show" { "grep" } else { "unknown" };
        let out = nit(&[cmd, "--system", "x86_64-linux", "--index", INDEX, q]);
        assert_eq!(out.status.code(), Some(1));
        assert!(out.stdout.is_empty());
    }
}

#[test]
fn refuses_missing_system_wrong_system_and_bad_file() {
    let bad = concat!(env!("CARGO_MANIFEST_DIR"), "/Cargo.toml");
    for out in [
        nit(&["show", "--index", INDEX, "ripgrep"]),
        nit(&["search", "--index", INDEX, "--system", "linux", "ripgrep"]),
        nit(&["search", "--index", INDEX, "--index", INDEX, "ripgrep"]),
        nit(&[
            "show",
            "--index",
            bad,
            "--system",
            "aarch64-linux",
            "ripgrep",
        ]),
    ] {
        assert_eq!(out.status.code(), Some(2));
        assert!(out.stdout.is_empty());
        assert!(!out.stderr.is_empty());
    }
}

#[test]
fn cli_requires_exact_lock_and_complete_verified_closure() {
    use std::{fs, path::Path};
    let options = [
        "--index",
        INDEX,
        "--key",
        "tests/fixtures/demo.pub",
        "--signature",
        "tests/fixtures/demo.sig",
        "--system",
        "x86_64-linux",
        "ripgrep",
    ];
    let locked = nit(&[&["lock"][..], &options].concat());
    assert!(locked.status.success());

    let tmp = std::env::temp_dir().join(format!("nit-test-{}", std::process::id()));
    fs::create_dir(&tmp).unwrap();
    let lock = tmp.join("selection.lock");
    let run = || {
        nit(&[
            &[
                "closure",
                "--lock",
                lock.to_str().unwrap(),
                "--metadata",
                tmp.to_str().unwrap(),
            ][..],
            &options,
        ]
        .concat())
    };
    let expect_failure = |message: &str| {
        let result = run();
        assert_eq!(result.status.code(), Some(2));
        assert!(result.stdout.is_empty());
        let error = String::from_utf8_lossy(&result.stderr);
        assert!(error.contains(message), "{error}");
        assert_eq!(
            error.contains("local cache miss"),
            message.contains("local cache miss")
        );
    };
    fs::write(&lock, b"tampered").unwrap();
    expect_failure("lock does not match");
    fs::write(&lock, &locked.stdout).unwrap();
    let source = Path::new("tests/fixtures/ripgrep");
    for entry in source.read_dir().unwrap() {
        let entry = entry.unwrap();
        fs::copy(entry.path(), tmp.join(entry.file_name())).unwrap();
    }
    let valid = run();
    assert!(valid.status.success());
    assert_eq!(String::from_utf8(valid.stdout).unwrap().lines().count(), 8);
    let root = tmp.join("y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p.narinfo");
    fs::remove_file(&root).unwrap();
    expect_failure(&format!(
        "root /nix/store/y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p-ripgrep-15.2.0: local cache miss: cannot read narinfo {}",
        root.display()
    ));
    fs::copy(source.join(root.file_name().unwrap()), &root).unwrap();

    // Damage an indirect dependency, leaving the root metadata valid.
    let dependency = "dependency /nix/store/i2fnvbk2zf0ja5aqqg18gygfkv001y9m-gcc-16.2.0-libgcc";
    let leaf = tmp.join("i2fnvbk2zf0ja5aqqg18gygfkv001y9m.narinfo");
    let original = fs::read_to_string(&leaf).unwrap();
    // Even an otherwise valid signed record must match the requested path.
    fs::copy(&root, &leaf).unwrap();
    expect_failure("unexpected StorePath");
    fs::write(&leaf, vec![b'X'; 65537]).unwrap();
    expect_failure("exceeds 65536 bytes");
    let altered = original.replace("202344", "202345");
    fs::write(&leaf, altered).unwrap();
    expect_failure(&format!(
        "{dependency}: invalid narinfo {}: invalid Ed25519 signature",
        leaf.display()
    ));
    fs::remove_file(&leaf).unwrap();
    expect_failure(&format!(
        "{dependency}: local cache miss: cannot read narinfo {}",
        leaf.display()
    ));
    #[cfg(unix)]
    {
        let target = source
            .join(leaf.file_name().unwrap())
            .canonicalize()
            .unwrap();
        std::os::unix::fs::symlink(target, &leaf).unwrap();
        expect_failure("expected regular file");
    }
    fs::remove_dir_all(tmp).unwrap();
}
