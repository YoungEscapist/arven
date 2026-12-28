//! Drive the offline CLI with only metadata from the checked-in fixtures.
use std::fs;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::sync::atomic::{AtomicUsize, Ordering};

const RG: &str = "y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p.narinfo";
const HELLO: &str = "s8pga4pj15p7yhx2ksgcy12rif9xqbrc.narinfo";
const GCC: &str = "3r57nrabqka34f0rscv7i167sivz3fly.narinfo";
const PCRE: &str = "64hlzai4rmv2kp593yfcl6syxw87a6vw.narinfo";
const GLIBC: &str = "fnbham638axrrfpkmkhrmkhs50d76cyh.narinfo";
const LIBGCC: &str = "i2fnvbk2zf0ja5aqqg18gygfkv001y9m.narinfo";
const FIXTURES: &str = "tests/fixtures/ripgrep";

struct Temp(PathBuf);

impl Temp {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let path = std::env::temp_dir().join(format!(
            "nit-missing-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn import(&self, name: &str) {
        fs::copy(Path::new(FIXTURES).join(name), self.0.join(name)).unwrap();
    }

    fn command(&self, op: &str, packages: &[&str]) -> Output {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_nit"));
        cmd.env_clear().env("PATH", "").args([
            op,
            "--index",
            "catalog/small.tsv",
            "--system",
            "x86_64-linux",
            "--key",
            "tests/fixtures/demo.pub",
            "--signature",
            "tests/fixtures/demo.sig",
        ]);
        if op != "lock" {
            cmd.arg("--metadata")
                .arg(&self.0)
                .arg("--lock")
                .arg(self.0.join("lock"));
        }
        cmd.args(packages).output().unwrap()
    }

    fn lock(&self, packages: &[&str]) {
        let result = self.command("lock", packages);
        assert!(result.status.success(), "{result:?}");
        fs::write(self.0.join("lock"), result.stdout).unwrap();
    }

    fn expect(&self, packages: &[&str], names: &[&str]) {
        let out = self.command("missing", packages);
        assert!(out.status.success() && out.stderr.is_empty(), "{out:?}");
        let expected = names
            .iter()
            .map(|name| format!("{name}\n"))
            .collect::<String>();
        assert_eq!(String::from_utf8(out.stdout).unwrap(), expected);
    }
}

impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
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

#[test]
fn verified_roots_only_and_exact_lock_required() {
    let dir = Temp::new();
    let names = ["ripgrep", "hello"];
    dir.lock(&names);
    dir.expect(&names, &[HELLO, RG]);
    rejected(dir.command("missing", &["hello"]), "lock does not match");
    rejected(dir.command("missing", &["unknown"]), "package absent");
    fs::write(dir.0.join("lock"), b"modified").unwrap();
    rejected(dir.command("missing", &names), "lock does not match");
    assert_eq!(dir.0.read_dir().unwrap().count(), 1);
}

#[test]
fn discover_verified_edges_once_and_return_empty_when_complete() {
    let dir = Temp::new();
    let names = ["ripgrep"];
    dir.lock(&names);
    dir.import(RG);
    dir.expect(&names, &[GCC, PCRE, GLIBC]);
    dir.import(GCC);
    dir.import(PCRE);
    // GLIBC is referenced by all three loaded records. LIBGCC is indirect.
    dir.expect(&names, &[GLIBC, LIBGCC]);
    rejected(dir.command("closure", &names), "local cache miss");
    for entry in Path::new(FIXTURES).read_dir().unwrap() {
        dir.import(entry.unwrap().file_name().to_str().unwrap());
    }
    dir.expect(&names, &[]);
    // Objects beyond the first missing record cannot introduce further names.
    fs::remove_file(dir.0.join(RG)).unwrap();
    fs::write(dir.0.join(GLIBC), "ignored when unreachable").unwrap();
    dir.expect(&names, &[RG]);
}

#[test]
fn a_bad_record_suppresses_previously_discovered_missing_names() {
    let dir = Temp::new();
    let names = ["ripgrep", "hello"];
    dir.lock(&names);
    dir.import(RG);
    // HELLO sorts before RG, so no partial output must survive this failure.
    let record = dir.0.join(RG);
    let valid = fs::read_to_string(&record).unwrap();
    let altered = valid.replace("pcre2-10.49", "pcre2-10.48");
    assert_ne!(valid, altered);
    fs::write(&record, altered).unwrap();
    rejected(dir.command("missing", &names), "invalid Ed25519 signature");
    dir.import(RG);
    fs::copy(&record, dir.0.join(PCRE)).unwrap();
    rejected(dir.command("missing", &names), "unexpected StorePath");
    fs::write(dir.0.join(PCRE), vec![0; 65537]).unwrap();
    rejected(dir.command("missing", &names), "exceeds 65536 bytes");
}

#[test]
fn wrong_type_is_never_reported_as_missing() {
    let dir = Temp::new();
    dir.lock(&["ripgrep"]);
    let record = dir.0.join(RG);
    symlink("dangling", &record).unwrap();
    rejected(
        dir.command("missing", &["ripgrep"]),
        "expected regular file",
    );
    fs::remove_file(&record).unwrap();
    fs::create_dir(&record).unwrap();
    rejected(
        dir.command("missing", &["ripgrep"]),
        "expected regular file",
    );
}
