use super::*;
use crate::{nar, profile::tests::Temp};
use std::os::unix::fs::symlink;
use std::os::unix::net::UnixListener;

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
