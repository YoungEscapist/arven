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

#[test]
fn reject_length_changes_and_reserve_padded_size_before_read() {
    let mut bytes = &b"1234"[..];
    let mut dump = Dump::new(16).unwrap();
    assert!(dump.contents(&mut bytes, u64::MAX).is_err());
    assert!(dump.contents(&mut bytes, 9).is_err());
    assert_eq!(bytes, b"1234");
    assert_eq!(dump.remaining, 16);
    assert_eq!(
        dump.contents(&mut bytes, 3).unwrap_err().kind(),
        io::ErrorKind::InvalidData
    );
    let mut short = &b"abc"[..];
    assert_eq!(
        Dump::new(16)
            .unwrap()
            .contents(&mut short, 4)
            .unwrap_err()
            .kind(),
        io::ErrorKind::UnexpectedEof
    );
}
