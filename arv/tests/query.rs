//! Exercise the same signed queries as a guest with a private config directory.
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};
use std::sync::atomic::{AtomicUsize, Ordering};

const INDEX: &str = include_str!("../catalog/small.tsv");
const NATIVE: &str = std::env::consts::ARCH;

fn nit(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_nit"))
        .args(args)
        .env_clear()
        .env("PATH", "")
        .output()
        .unwrap()
}

#[test]
fn arv_help_preserves_compatibility_paths() {
    use std::os::unix::process::CommandExt;

    let arv = |args: &[&str]| {
        Command::new(env!("CARGO_BIN_EXE_nit"))
            .arg0("/bin/arv")
            .args(args)
            .env_clear()
            .output()
            .unwrap()
    };
    let out = arv(&["--help"]);
    assert!(out.status.success());
    let help = String::from_utf8(out.stdout).unwrap();
    assert!(help.starts_with("arv - offline package manager"));
    assert!(help.contains("  arv search "));
    assert!(help.contains("/etc/nit by default"));
    assert!(help.contains("/profile/nit.lock"));
    assert!(help.contains("/etc/nit/nixpkgs.names"));
    assert!(!help.contains("/etc/arv"));
    assert!(arv(&["source-plan", "--help"])
        .stdout
        .starts_with(b"usage: arv source-plan "));
    assert!(arv(&["discover"])
        .stderr
        .starts_with(b"arv: usage: arv discover "));
    assert!(nit(&["--help"])
        .stdout
        .starts_with(b"nit - offline package manager"));
}

fn rejected(out: Output) {
    assert_eq!(out.status.code(), Some(2), "{out:?}");
    assert!(out.stdout.is_empty());
    assert!(!out.stderr.is_empty());
}

struct Config(PathBuf);
impl Config {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let id = NEXT.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!("nit-query-{}-{id}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let config = Self(dir);
        fs::write(config.0.join("index.tsv"), INDEX).unwrap();
        for ext in ["pub", "sig"] {
            fs::copy(
                format!("tests/fixtures/demo.{ext}"),
                config.0.join(format!("index.{ext}")),
            )
            .unwrap();
        }
        let lock = config.lock(&format!("{NATIVE}-linux"));
        fs::write(config.0.join("nit.lock"), lock).unwrap();
        config
    }

    fn path(&self) -> &str {
        self.0.to_str().unwrap()
    }

    fn lock(&self, system: &str) -> String {
        let out = nit(&[
            "lock",
            "--index",
            "catalog/small.tsv",
            "--system",
            system,
            "--key",
            "tests/fixtures/demo.pub",
            "--signature",
            "tests/fixtures/demo.sig",
            "ripgrep",
            "hello",
        ]);
        assert!(out.status.success(), "{out:?}");
        String::from_utf8(out.stdout).unwrap()
    }

    fn list(&self) -> Output {
        let file = self.0.join("nit.lock");
        nit(&[
            "list",
            "--config",
            self.path(),
            "--lock",
            file.to_str().unwrap(),
        ])
    }
}

impl Drop for Config {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn help_and_invalid_options() {
    let out = nit(&["--help"]);
    assert!(out.status.success());
    assert!(out.stderr.is_empty());
    let text = String::from_utf8(out.stdout).unwrap();
    for phrase in [
        "nit systems",
        "nit discover [--names FILE]",
        "nit discover [--names FILE] [--system PLATFORM] --exact NAME...",
        "nit search",
        "nit show",
        "nit list",
        "nit verify --root DIR --system PLATFORM --metadata DIR [--config DIR]",
        "--system requires an explicit --lock FILE",
        "/etc/nit",
        "/profile/nit.lock",
    ] {
        assert!(text.contains(phrase));
    }
    for args in [
        &["--help", "extra"][..],
        &["list", "--config", "", "--lock", "file"],
        &["list", "--lock", "--config", "dir"],
        &["list", "--lock", "file", "--lock", "file"],
        &["list", "--config", "dir", "--config", "dir"],
        &[
            "show",
            "--config",
            "dir",
            "--index",
            "catalog/small.tsv",
            "--system",
            "x86_64-linux",
            "hello",
        ],
        &["search", "--config", "dir", "--lock", "file", "grep"],
        &[
            "lock",
            "--index",
            "catalog/small.tsv",
            "--system",
            "x86_64-linux",
            "--key",
            "tests/fixtures/demo.pub",
            "--signature",
            "tests/fixtures/demo.sig",
        ],
    ] {
        rejected(nit(args));
    }
}

#[test]
fn discovery_rejects_bad_options_before_opening_a_snapshot() {
    for rest in [
        &[][..],
        &["--exact"],
        &["--exact", ""],
        &["--exact", "--exact", "file"],
        &["--exact", "file", "file"],
        &["--exact", "file", "foo.bar"],
        &["--exact", "file", "_leading"],
        &["--exact", "file", "-leading"],
        &["--exact", "file", "bad/name"],
        &["--exact", "file", "bad\tname"],
        &["--exact", "file", "--system", "aarch64-linux"],
        &["--exact", "file", "--limit", "5"],
        &["--limit", "5", "--exact", "file"],
        &["--system", "native", "--exact", "file"],
        &[
            "--system",
            "aarch64-linux",
            "--system",
            "aarch64-linux",
            "--exact",
            "file",
        ],
        &["--limit", "0", "rg"],
        &["--limit", "01", "rg"],
        &["--limit", "1001", "rg"],
        &["--limit", "4", "--limit", "4", "rg"],
        &["--names", "second", "rg"],
        &["--system", "native", "rg"],
        &["--index", "index", "rg"],
        &["--config", "catalog", "rg"],
        &["--", "rg"],
        &["rg", "extra"],
        &[""],
        &["foo.bar"],
        &["foo\tbar"],
        &["--help"],
    ] {
        let mut args = vec!["discover", "--names", "missing"];
        args.extend_from_slice(rest);
        let out = nit(&args);
        assert!(
            out.stderr.starts_with(b"nit: usage: nit discover"),
            "{args:?}"
        );
        rejected(out);
    }
}

#[test]
fn exact_name_and_batch_limits_are_checked_before_loading() {
    let names = (0..129).map(|i| format!("name{i}")).collect::<Vec<_>>();
    for batch in [&names[..], &["x".repeat(129)]] {
        let mut args = vec!["discover", "--names", "missing", "--exact"];
        args.extend(batch.iter().map(String::as_str));
        let out = nit(&args);
        assert!(out.stderr.starts_with(b"nit: usage: nit discover"));
        rejected(out);
    }
}

#[test]
#[ignore = "requires the pinned target/nixpkgs.names"]
fn exact_batches_in_the_pinned_snapshot() {
    let file = "target/nixpkgs.names";
    let text = fs::read_to_string(file).unwrap();
    let mut batch: Vec<_> = text
        .lines()
        .skip(1)
        .filter_map(|line| line.strip_suffix("\tboth"))
        .take(128)
        .collect();
    assert_eq!(batch.len(), 128);
    batch.reverse();
    for system in ["x86_64-linux", "aarch64-linux"] {
        let base = ["discover", "--names", file, "--system", system, "--exact"];
        for names in [&["which", "file"][..], &["vim"], &batch] {
            let out = nit(&[&base[..], names].concat());
            assert!(out.status.success(), "{out:?}");
            assert!(out.stderr.is_empty());
            let expected: String = names
                .iter()
                .map(|name| format!("{name}\t{system}\tcandidate\n"))
                .collect();
            assert_eq!(out.stdout, expected.as_bytes());
        }
        let out = nit(&[&base[..], &["file", "file-ren", "FILE", "which"]].concat());
        assert_eq!(out.status.code(), Some(1), "{out:?}");
        assert!(out.stdout.is_empty());
        let message = String::from_utf8(out.stderr).unwrap();
        assert!(
            message.contains(system) && message.contains("FILE") && message.contains("file-ren"),
            "{message}"
        );
        assert!(!message.contains("which"), "{message}");
    }
    let out = nit(&["discover", "--names", file, "--exact", "file"]);
    assert!(out.status.success(), "{out:?}");
    assert_eq!(
        out.stdout,
        format!("file\t{NATIVE}-linux\tcandidate\n").as_bytes()
    );
    let out = nit(&["discover", "--names", file, "--limit", "1", "FILE"]);
    assert!(out.status.success(), "{out:?}");
    assert_eq!(
        out.stdout,
        format!("file\t{NATIVE}-linux\tcandidate\n").as_bytes()
    );
}

#[test]
fn discovery_does_not_trust_a_signed_catalogue_as_a_names_file() {
    let c = Config::new();
    let names = c.0.join("nixpkgs.names");
    let args = ["discover", "--names", names.to_str().unwrap(), "hello"];
    let exact = [
        "discover",
        "--names",
        names.to_str().unwrap(),
        "--exact",
        "hello",
        "ripgrep",
    ];
    rejected(nit(&args));
    rejected(nit(&exact));
    std::os::unix::fs::symlink("index.tsv", &names).unwrap();
    let out = nit(&args);
    assert!(String::from_utf8_lossy(&out.stderr).contains("expected regular file"));
    rejected(out);
    rejected(nit(&exact));
    fs::remove_file(&names).unwrap();
    fs::write(&names, INDEX).unwrap();
    let out = nit(&args);
    assert!(String::from_utf8_lossy(&out.stderr).contains("does not match the pinned"));
    rejected(out);
    let out = nit(&exact);
    assert!(String::from_utf8_lossy(&out.stderr).contains("does not match the pinned"));
    rejected(out);
    fs::File::create(&names)
        .unwrap()
        .set_len((2 << 20) + 1)
        .unwrap();
    rejected(nit(&args));
    rejected(nit(&exact));
    assert!(c.list().status.success());
}

#[test]
fn native_queries_use_signed_index_and_verified_lock() {
    let cfg = Config::new();
    let result = nit(&["search", "--config", cfg.path(), "grep"]);
    assert!(result.status.success());
    assert_eq!(result.stdout, b"ripgrep\t15.2.0\n");
    let result = nit(&["show", "--config", cfg.path(), "ripgrep"]);
    assert!(result.status.success());
    let text = String::from_utf8(result.stdout).unwrap();
    assert!(text.contains(&format!("system: {NATIVE}-linux\n")));
    let out = nit(&["show", "--config", cfg.path(), "grep"]);
    assert_eq!(out.status.code(), Some(1));
    assert!(out.stdout.is_empty());

    let result = cfg.list();
    assert!(result.status.success(), "{result:?}");
    assert_eq!(result.stdout, b"hello\t2.12.3\nripgrep\t15.2.0\n");
    let lock = cfg.0.join("nit.lock");
    let reverse = nit(&[
        "list",
        "--lock",
        lock.to_str().unwrap(),
        "--config",
        cfg.path(),
    ]);
    assert!(reverse.status.success());
    assert_eq!(reverse.stdout, result.stdout);

    // Empty profiles are valid after the last removal.
    let text = fs::read_to_string(&lock).unwrap();
    let header = text.lines().next().unwrap().rsplit_once('\t').unwrap().0;
    fs::write(lock, format!("{header}\t0\n")).unwrap();
    let result = cfg.list();
    assert!(result.status.success());
    assert!(result.stdout.is_empty());
}

#[test]
fn offline_root_never_overrides_an_explicit_list() {
    let cfg = Config::new();
    let list = |args: &[&str]| {
        Command::new(env!("CARGO_BIN_EXE_nit"))
            .arg("list")
            .args(args)
            .env_clear()
            .env("NIT_OFFLINE_ROOT", "invalid-relative-root")
            .output()
            .unwrap()
    };
    let lock = cfg.0.join("other.lock");
    for target in ["x86_64-linux", "aarch64-linux"] {
        fs::write(&lock, cfg.lock(target)).unwrap();
        let out = list(&[
            "--system",
            target,
            "--lock",
            lock.to_str().unwrap(),
            "--config",
            cfg.path(),
        ]);
        assert!(out.status.success(), "{out:?}");
        assert_eq!(out.stdout, b"hello\t2.12.3\nripgrep\t15.2.0\n");
    }
    for args in [&["typo"][..], &["--lock"], &["--system", "x86_64-linux"]] {
        let out = list(args);
        assert!(
            out.stderr
                .starts_with(b"nit: nit - offline package manager"),
            "{out:?}"
        );
        rejected(out);
    }
    #[cfg(feature = "offline-profile")]
    {
        let out = list(&[]);
        assert!(String::from_utf8_lossy(&out.stderr).contains("NIT_OFFLINE_ROOT must be"));
        rejected(out);
    }
}

#[test]
fn list_checks_explicit_platform_and_paths_against_signed_index() {
    let cfg = Config::new();
    let path = cfg.0.join("other.lock");
    let file = path.to_str().unwrap();
    let dir = cfg.path();
    let list = |platform| {
        nit(&[
            "list", "--system", platform, "--lock", file, "--config", dir,
        ])
    };
    for (system, other) in [
        ("aarch64-linux", "x86_64-linux"),
        ("x86_64-linux", "aarch64-linux"),
    ] {
        let lock = cfg.lock(system);
        fs::write(file, &lock).unwrap();
        let result = list(system);
        assert!(result.status.success(), "{result:?}");
        assert_eq!(result.stdout, b"hello\t2.12.3\nripgrep\t15.2.0\n");
        let reverse = nit(&["list", "--config", dir, "--lock", file, "--system", system]);
        assert!(reverse.status.success(), "{reverse:?}");
        assert_eq!(reverse.stdout, result.stdout);
        rejected(list(other));

        // A matching platform in the header cannot authorize foreign store paths.
        fs::write(file, lock.replacen(system, other, 1)).unwrap();
        rejected(list(other));
    }
}

#[test]
fn list_requires_explicit_lock_before_opening_the_default_profile() {
    let cfg = Config::new();
    for system in ["aarch64-linux", "x86_64-linux"] {
        let out = nit(&["list", "--config", cfg.path(), "--system", system]);
        assert!(String::from_utf8_lossy(&out.stderr)
            .contains("--system requires an explicit --lock FILE"));
        rejected(out);
    }
}

#[test]
fn signed_queries_select_exactly_one_system_and_count_all_rows() {
    let cfg = Config::new();
    let dir = cfg.path();
    let systems = nit(&["systems", "--config", dir]);
    assert!(systems.status.success(), "{systems:?}");
    assert_eq!(systems.stdout, b"aarch64-linux\t6\nx86_64-linux\t6\n");
    for system in ["aarch64-linux", "x86_64-linux"] {
        let search = nit(&["search", "--config", dir, "--system", system, "grep"]);
        assert!(search.status.success(), "{search:?}");
        assert_eq!(search.stdout, b"ripgrep\t15.2.0\n");
        let show = nit(&["show", "--system", system, "--config", dir, "ripgrep"]);
        assert!(show.status.success(), "{show:?}");
        let prefix = format!("{system}\tripgrep\t15.2.0\t");
        let expected = INDEX.lines().find_map(|r| r.strip_prefix(&prefix)).unwrap();
        let body = String::from_utf8(show.stdout).unwrap();
        assert!(body.contains(&format!("\nsystem: {system}\n")));
        assert!(body.ends_with(&format!("\npath: {expected}\n")));
        let missing = nit(&["show", "--config", dir, "--system", system, "grep"]);
        assert_eq!(missing.status.code(), Some(1));
        assert!(missing.stdout.is_empty());
    }
}

#[test]
fn signed_queries_cover_unselected_rows_and_preview_stays_explicit() {
    let cfg = Config::new();
    let dir = cfg.path();
    let index = cfg.0.join("index.tsv");
    let file = index.to_str().unwrap();
    // Only the ARM record changes. The x86 query must still abort before printing.
    let edited = INDEX.replacen(
        "aarch64-linux\ttree\t2.3.2",
        "aarch64-linux\ttree\t2.3.3",
        1,
    );
    assert_ne!(edited, INDEX);
    fs::write(&index, edited).unwrap();
    rejected(nit(&["systems", "--config", dir]));
    rejected(nit(&[
        "search",
        "--config",
        dir,
        "--system",
        "x86_64-linux",
        "grep",
    ]));
    rejected(nit(&[
        "show",
        "--system",
        "x86_64-linux",
        "--config",
        dir,
        "hello",
    ]));
    for args in [
        [
            "search",
            "--index",
            file,
            "--system",
            "aarch64-linux",
            "tree",
        ],
        [
            "search",
            "--system",
            "aarch64-linux",
            "--index",
            file,
            "tree",
        ],
    ] {
        let preview = nit(&args);
        assert!(preview.status.success(), "{preview:?}");
        assert_eq!(preview.stdout, b"tree\t2.3.3\n");
    }
}

#[test]
fn reject_ambiguous_platform_or_catalogue_options() {
    let cfg = Config::new();
    let dir = cfg.path();
    let file = "catalog/small.tsv";
    let arm = "aarch64-linux";
    let lock = cfg.0.join("nit.lock");
    let profile = lock.to_str().unwrap();
    for args in [
        &["systems", "--config", dir, "extra"][..],
        &["systems", "--config", dir, "--config", dir],
        &["systems", "--config", dir, "--system", arm],
        &["systems", "--index", file, "--system", arm],
        &[
            "list", "--config", dir, "--lock", profile, "--system", "linux",
        ],
        &[
            "list", "--config", dir, "--lock", profile, "--system", arm, "--system", arm,
        ],
        &["list", "--index", file, "--system", arm, "--lock", profile],
        &[
            "show", "--config", dir, "--system", arm, "--system", arm, "hello",
        ],
        &[
            "search",
            "--system",
            arm,
            "--config",
            dir,
            "--system",
            "x86_64-linux",
            "grep",
        ],
        &["search", "--system", arm, "--config", dir, "grep", "extra"],
        &["show", "--system", "linux", "--config", dir, "hello"],
        &["show", "--config", dir, "--system", arm],
        &[
            "show", "--config", dir, "--system", "--config", dir, "hello",
        ],
        &["show", "--index", file, "hello"],
        &[
            "show", "--index", file, "--system", arm, "--config", dir, "hello",
        ],
        &[
            "show", "--config", dir, "--index", file, "--system", arm, "hello",
        ],
        &[
            "show", "--system", arm, "--index", file, "--index", file, "hello",
        ],
    ] {
        rejected(nit(args));
    }
}

#[test]
fn reject_tampered_config_before_any_output() {
    for (name, bytes) in [
        ("index.tsv", INDEX.replace("15.2.0", "16.2.0").into_bytes()),
        ("index.pub", vec![0; 32]),
        ("index.sig", vec![0; 64]),
        ("index.sig", vec![0; 63]),
    ] {
        let cfg = Config::new();
        fs::write(cfg.0.join(name), bytes).unwrap();
        rejected(nit(&["systems", "--config", cfg.path()]));
        rejected(nit(&[
            "search",
            "--config",
            cfg.path(),
            "--system",
            "aarch64-linux",
            "grep",
        ]));
        rejected(nit(&["search", "--config", cfg.path(), "grep"]));
        rejected(nit(&["show", "--config", cfg.path(), "hello"]));
        rejected(cfg.list());
        let lock = cfg.0.join("arm.lock");
        fs::write(&lock, cfg.lock("aarch64-linux")).unwrap();
        rejected(nit(&[
            "list",
            "--config",
            cfg.path(),
            "--system",
            "aarch64-linux",
            "--lock",
            lock.to_str().unwrap(),
        ]));
    }
}

#[test]
fn reject_foreign_modified_or_noncanonical_profile() {
    let cfg = Config::new();
    let lock = cfg.0.join("nit.lock");
    let text = fs::read_to_string(&lock).unwrap();
    let rows: Vec<_> = text.lines().collect();
    let foreign = if NATIVE == "x86_64" {
        "aarch64-linux"
    } else {
        "x86_64-linux"
    };
    for bad in [
        cfg.lock(foreign),
        text.replace("15.2.0", "15.2.1"),
        text.replacen("/nix/store/", "/tmp/", 1),
        text.replace("ripgrep\t", "unknown\t"),
        text.replace("ripgrep\t", "hello\t"),
        text.replace("sha256:", "sha256:f"),
        text.trim_end().to_owned(),
        format!("{}\n{}\n{}\n", rows[0], rows[2], rows[1]),
        String::new(),
    ] {
        fs::write(&lock, bad).unwrap();
        rejected(cfg.list());
    }
}

#[test]
fn verify_requires_separate_root_system_and_metadata_arguments() {
    let system = "x86_64-linux";
    for args in [
        &["verify"][..],
        &["verify", "--system", system, "--metadata", "meta"],
        &["verify", "--root", "img", "--metadata", "meta"],
        &["verify", "--root", "img", "--system", system],
        &[
            "verify",
            "--root",
            "img",
            "--system",
            "linux",
            "--metadata",
            "meta",
        ],
        &[
            "verify",
            "--root",
            "img",
            "--system",
            system,
            "--metadata",
            "meta",
            "--root",
            "img",
        ],
        &[
            "verify",
            "--root",
            "img",
            "--system",
            system,
            "--metadata",
            "meta",
            "--index",
            "index.tsv",
        ],
        &[
            "verify",
            "--root",
            "img",
            "--system",
            system,
            "--metadata",
            "meta",
            "extra",
        ],
        &["list", "--root", "img"],
    ] {
        let out = nit(args);
        assert!(
            String::from_utf8_lossy(&out.stderr).contains("nit verify --root"),
            "{out:?}"
        );
        rejected(out);
    }
}
