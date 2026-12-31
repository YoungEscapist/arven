use super::*;
use crate::{nar, nar_dump::BUFFER, profile::tests::Temp};
use std::fs;
use std::os::unix::fs::{symlink, PermissionsExt};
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
    assert_eq!(
        nar_hash(&item, size).unwrap(),
        sodium::sha256_nix32(&data).unwrap()
    );
    assert!(nar_hash(&item, size - 8).is_err());
    assert!(nar_hash(&item, size + 8).is_err());
    assert!(nar_hash(&item, u64::MAX).is_err());
    let info = VerifiedNarInfo {
        file_hash: String::new(),
        file_size: 0,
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
    assert!(nar_hash(&root.0, 2048)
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
    assert!(nar_hash(&root.0, 64 * 1024)
        .unwrap_err()
        .to_string()
        .contains("limits"));
}

#[test]
fn streamed_files_include_every_byte_and_canonical_padding() {
    let root = Temp::new();
    let item = root.0.join("file");
    for len in [0, 1, 7, 8, BUFFER - 1, BUFFER, BUFFER + 1, 3 * BUFFER + 5] {
        let mut contents: Vec<_> = (0..len).map(|i| (i % 251) as u8).collect();
        let data = nar_fields(&[
            b"nix-archive-1",
            b"(",
            b"type",
            b"regular",
            b"contents",
            &contents,
            b")",
        ]);
        let expected = sodium::sha256_nix32(&data).unwrap();
        let size = data.len() as u64;
        fs::write(&item, &contents).unwrap();
        assert_eq!(nar_hash(&item, size).unwrap(), expected, "size {len}");
        if let Some(last) = contents.last_mut() {
            *last ^= 1;
            fs::write(&item, contents).unwrap();
            assert_ne!(nar_hash(&item, size).unwrap(), expected);
        }
    }
}

#[cfg(feature = "source-image")]
#[test]
fn binary_nar_verification_hashes_regular_data_without_parsing_store_tokens() {
    let temp = Temp::new();
    let item = temp.0.join("file");
    let payload = b"prefix/nix/store/incomplete\x00";
    let data = nar_fields(&[
        b"nix-archive-1",
        b"(",
        b"type",
        b"regular",
        b"contents",
        payload,
        b")",
    ]);
    fs::write(&item, payload).unwrap();
    let mut info = VerifiedNarInfo {
        file_hash: String::new(),
        file_size: 0,
        path: "/nix/store/example".into(),
        nar_size: data.len() as u64,
        nar_hash: sodium::sha256_nix32(&data).unwrap(),
        references: vec![],
        url: String::new(),
        compression: "zstd".into(),
    };
    super::super::source::verify_binary(&item, &info).unwrap();
    info.nar_size += 8;
    assert!(super::super::source::verify_binary(&item, &info).is_err());
    info.nar_size -= 8;
    let mut tampered = *payload;
    tampered[0] ^= 1;
    fs::write(&item, tampered).unwrap();
    assert!(super::super::source::verify_binary(&item, &info)
        .unwrap_err()
        .to_string()
        .contains("store item hash mismatch"));
}
