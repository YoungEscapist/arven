use super::*;
use std::os::unix::fs::symlink;
use std::os::unix::net::UnixListener;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};

struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        static ID: AtomicUsize = AtomicUsize::new(0);
        let path = std::env::temp_dir().join(format!(
            "nit-encode-{}-{}",
            std::process::id(),
            ID.fetch_add(1, Ordering::Relaxed)
        ));
        fs::DirBuilder::new().mode(0o700).create(&path).unwrap();
        Self(path)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn nar_fields(parts: &[&[u8]]) -> Vec<u8> {
    let mut result = Vec::new();
    for token in parts {
        result.extend((token.len() as u64).to_le_bytes());
        result.extend(*token);
        result.resize(result.len().next_multiple_of(8), 0);
    }
    result
}

#[test]
fn signed_bytes_round_trip_without_following_symlinks() {
    let temp = Temp::new();
    let data = nar_fields(&[
        b"nix-archive-1",
        b"(",
        b"type",
        b"directory",
        b"entry",
        b"(",
        b"name",
        b"bin",
        b"node",
        b"(",
        b"type",
        b"directory",
        b"entry",
        b"(",
        b"name",
        b"tool",
        b"node",
        b"(",
        b"type",
        b"regular",
        b"executable",
        b"",
        b"contents",
        b"abc\0d",
        b")",
        b")",
        b")",
        b")",
        b"entry",
        b"(",
        b"name",
        b"link",
        b"node",
        b"(",
        b"type",
        b"symlink",
        b"target",
        b"../../absent",
        b")",
        b")",
        b"entry",
        b"(",
        b"name",
        b"\xff",
        b"node",
        b"(",
        b"type",
        b"regular",
        b"contents",
        b"12345678",
        b")",
        b")",
        b")",
    ]);
    let size = data.len() as u64;
    let item = nar::extract(data.as_slice(), &temp.0.join("nar"), size).unwrap();
    assert_eq!(encode(&item, size).unwrap(), data);
    assert!(encode(&item, size - 8).is_err());
    assert!(encode(&item, size + 8).is_err());
    assert!(encode(&item, u64::MAX).is_err());
    let info = VerifiedNarInfo {
        path: "/nix/store/sample".into(),
        nar_size: size,
        nar_hash: sodium::sha256_nix32(&data).unwrap(),
        references: vec![],
        url: String::new(),
        compression: "zstd".into(),
    };
    verify(&item, &info).unwrap();
    fs::write(item.join("bin/tool"), b"bbc\0d").unwrap();
    assert!(verify(&item, &info).is_err());
    fs::write(item.join("bin/tool"), b"abc\0d").unwrap();
    fs::set_permissions(item.join("bin/tool"), fs::Permissions::from_mode(0o644)).unwrap();
    assert!(verify(&item, &info).is_err());
    fs::set_permissions(item.join("bin/tool"), fs::Permissions::from_mode(0o755)).unwrap();
    fs::remove_file(item.join("link")).unwrap();
    symlink("../../changed", item.join("link")).unwrap();
    assert!(verify(&item, &info).is_err());
}

#[test]
fn reject_special_files_and_unbounded_trees() {
    let root = Temp::new();
    let path = root.0.join("socket");
    let listener = UnixListener::bind(&path).unwrap();
    assert!(encode(&root.0, 2048)
        .unwrap_err()
        .to_string()
        .contains("object type"));
    drop(listener);
    fs::remove_file(path).unwrap();
    let mut deep = root.0.clone();
    for _ in 0..129 {
        deep.push("a");
        fs::create_dir(&deep).unwrap();
    }
    assert!(encode(&root.0, 64 * 1024)
        .unwrap_err()
        .to_string()
        .contains("limits"));
}

#[test]
fn interrupted_writers_never_block_a_new_offline_operation() {
    let root = Temp::new();
    let pending = root.0.join(format!(".nit-work-{}-0", std::process::id()));
    fs::create_dir(&pending).unwrap();
    for name in [".nit-profile", ".nit-candidate", ".nit-switch"] {
        fs::write(pending.join(name), b"previous transaction").unwrap();
    }
    let fresh = super::super::Scratch::new(&root.0).unwrap();
    assert_ne!(fresh.0, pending);
    let path = fresh.0.clone();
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
    let run = || check(&root.0, std::iter::once(&info), Some((&archives, &root.0)));
    assert!(run().is_err());
    assert_eq!(fs::read(stage.join("keep")).unwrap(), b"preserve");
    fs::remove_dir_all(&stage).unwrap();
    assert!(run().is_err());
    assert!(!stage.exists());
    symlink("absent", &store).unwrap();
    assert!(run().unwrap_err().to_string().contains("differs"));
    assert_eq!(fs::read_link(store).unwrap(), Path::new("absent"));
}
