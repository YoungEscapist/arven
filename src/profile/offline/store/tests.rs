use super::*;
use crate::profile::tests::Temp;
use std::os::unix::fs::symlink;

#[test]
fn interrupted_writers_never_block_a_new_offline_operation() {
    let root = Temp::new();
    let pending = root.0.join(format!(".nit-work-{}-0", std::process::id()));
    fs::create_dir(&pending).unwrap();
    for name in [".nit-profile", ".nit-candidate", ".nit-switch"] {
        fs::write(pending.join(name), b"previous transaction").unwrap();
    }
    let fresh = super::super::Scratch::new(&root.0).unwrap();
    assert_ne!(fresh.path, pending);
    let path = fresh.path.clone();
    fs::write(path.join(".nit-switch"), b"new transaction").unwrap();
    drop(fresh);
    assert!(!path.exists());
    assert_eq!(
        fs::read(pending.join(".nit-switch")).unwrap(),
        b"previous transaction"
    );
}

#[test]
fn private_stage_and_store_links_are_never_overwritten() {
    let root = Temp::new();
    let missing = "/nix/store/00000000000000000000000000000000-empty";
    let store = install::store_item(&root.0, missing);
    fs::create_dir_all(store.parent().unwrap()).unwrap();
    let info = VerifiedNarInfo {
        file_hash: String::new(),
        file_size: 0,
        path: missing.into(),
        nar_size: 128,
        nar_hash: "unused".into(),
        references: vec![],
        url: "nar/missing".into(),
        compression: "zstd".into(),
    };
    let archives = root.0.join("cache");
    fs::create_dir_all(archives.join("nar")).unwrap();
    let stage = root.0.join(".nit-candidate");
    fs::create_dir(&stage).unwrap();
    fs::write(stage.join("keep"), b"preserve").unwrap();
    let run = || ensure(&root.0, std::iter::once(&info), &archives, &root.0);
    assert!(run().is_err());
    assert_eq!(fs::read(stage.join("keep")).unwrap(), b"preserve");
    fs::remove_dir_all(&stage).unwrap();
    assert!(run().is_err());
    assert!(!stage.exists());
    symlink("absent", &store).unwrap();
    assert!(run().unwrap_err().to_string().contains("differs"));
    assert_eq!(fs::read_link(store).unwrap(), Path::new("absent"));
}
