use std::fs;
use std::os::unix::fs::symlink;
use std::process::Command;

#[test]
fn no_install_on_existing_link_bad_lock_or_missing_archive() {
    let root = std::env::temp_dir().join(format!("nit-test-install-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let dest = root.join("image");
    let lock = root.join("selection.lock");
    let options = [
        "--index",
        "catalog/small.tsv",
        "--key",
        "tests/fixtures/demo.pub",
        "--signature",
        "tests/fixtures/demo.sig",
        "--system",
        "x86_64-linux",
        "ripgrep",
    ];
    let run = || {
        Command::new(env!("CARGO_BIN_EXE_nit"))
            .arg("install")
            .arg("--root")
            .arg(&dest)
            .arg("--archives")
            .arg(&root)
            .arg("--metadata")
            .arg("tests/fixtures/ripgrep")
            .arg("--lock")
            .arg(&lock)
            .args(options)
            .output()
            .unwrap()
    };
    let reject = |msg: &str| {
        let p = run();
        assert_eq!(p.status.code(), Some(2));
        assert!(String::from_utf8_lossy(&p.stderr).contains(msg), "{p:?}");
    };
    fs::write(&lock, "bad").unwrap();
    reject("lock does not match");
    assert!(!dest.exists());
    let result = Command::new(env!("CARGO_BIN_EXE_nit"))
        .arg("lock")
        .args(options)
        .output()
        .unwrap();
    assert!(result.status.success());
    fs::write(&lock, result.stdout).unwrap();
    reject("missing or non-regular archive");
    assert_eq!(fs::read_dir(&root).unwrap().count(), 1);
    symlink("does-not-exist", &dest).unwrap();
    reject("image root must be new");
    assert!(dest.is_symlink());
    fs::remove_file(&dest).unwrap();
    fs::create_dir(&dest).unwrap();
    reject("image root must be new");
    assert!(dest.is_dir());
    fs::remove_dir_all(&root).unwrap();
}
