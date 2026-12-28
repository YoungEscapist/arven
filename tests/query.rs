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
        "nit search",
        "nit show",
        "nit list",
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
fn reject_tampered_config_before_any_output() {
    for (name, bytes) in [
        ("index.tsv", INDEX.replace("15.2.0", "16.2.0").into_bytes()),
        ("index.pub", vec![0; 32]),
        ("index.sig", vec![0; 64]),
        ("index.sig", vec![0; 63]),
    ] {
        let cfg = Config::new();
        fs::write(cfg.0.join(name), bytes).unwrap();
        rejected(nit(&["search", "--config", cfg.path(), "grep"]));
        rejected(nit(&["show", "--config", cfg.path(), "hello"]));
        rejected(cfg.list());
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
