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
        assert!(p.stdout.is_empty());
        let error = String::from_utf8_lossy(&p.stderr);
        assert!(error.contains(msg), "{error}");
        assert_eq!(
            error.contains("local cache miss"),
            msg.contains("local cache miss")
        );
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
    let dependency = "dependency /nix/store/3r57nrabqka34f0rscv7i167sivz3fly-gcc-16.2.0-lib";
    let nar = root.join("nar");
    let file = nar.join("0cfc2vlx3gdm1pffdvvka3s07gv75zyfqnz8sba14dmi9zqhp2m1.nar.zst");
    let archive = file.display();
    fs::write(&nar, "not a directory").unwrap();
    reject(&format!("{dependency}: cannot inspect archive {archive}"));
    fs::remove_file(&nar).unwrap();
    fs::create_dir(&nar).unwrap();
    symlink("does-not-exist", &file).unwrap();
    reject(&format!(
        "{dependency}: expected regular file for archive: {archive}"
    ));
    fs::remove_file(&file).unwrap();
    fs::write(&file, "broken archive").unwrap();
    reject(&format!(
        "{dependency}: invalid zstd stream or NarSize: {archive}"
    ));
    fs::remove_file(&file).unwrap();
    reject(&format!(
        "{dependency}: local cache miss: cannot read archive {archive}"
    ));
    fs::remove_dir(&nar).unwrap();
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
