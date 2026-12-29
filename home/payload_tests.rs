//! Exercise the wire format independently of the VM transport and launcher.
use super::{pack, restore, validate, MAX};
use std::ffi::OsStr;
use std::fs::{self, File};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{symlink, DirBuilderExt, PermissionsExt};
use std::os::unix::net::UnixListener;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};

struct Private(PathBuf);

impl Private {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let id = NEXT.fetch_add(1, Ordering::Relaxed);
        let name = format!("nixith home {}-{id}", std::process::id());
        let path = std::env::temp_dir().canonicalize().unwrap().join(name);
        fs::DirBuilder::new().mode(0o700).create(&path).unwrap();
        Self(path)
    }
}

impl Drop for Private {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn wire(entries: &[(u8, &[u8], &[u8])]) -> Vec<u8> {
    let mut bytes = b"NXHOME1\n".to_vec();
    bytes.extend((entries.len() as u32).to_be_bytes());
    for (kind, path, body) in entries {
        bytes.push(*kind);
        bytes.extend((path.len() as u16).to_be_bytes());
        bytes.extend((body.len() as u32).to_be_bytes());
        bytes.extend(*path);
        bytes.extend(*body);
    }
    bytes
}

fn mode(path: &Path) -> u32 {
    path.metadata().unwrap().permissions().mode() & 0o7777
}

#[test]
fn roundtrip_binary_exec_unicode_and_empty_directories() {
    let src = Private::new();
    let dst = Private::new();
    assert_eq!(pack(&src.0).unwrap(), b"NXHOME1\n\0\0\0\0");
    restore(&dst.0, &wire(&[])).unwrap();

    // A depth-first traversal would put a/b before a. in the wire stream.
    fs::create_dir(src.0.join("a")).unwrap();
    fs::write(src.0.join("a/b"), b"\0\xff\n").unwrap();
    fs::write(src.0.join("a."), b"shell").unwrap();
    fs::set_permissions(src.0.join("a."), fs::Permissions::from_mode(0o755)).unwrap();
    fs::create_dir(src.0.join("a/пусто")).unwrap();
    fs::write(src.0.join("мой файл"), b"").unwrap();
    let expected = wire(&[
        (0, b"a", b""),
        (2, b"a.", b"shell"),
        (1, b"a/b", b"\0\xff\n"),
        (0, "a/пусто".as_bytes(), b""),
        (1, "мой файл".as_bytes(), b""),
    ]);
    assert_eq!(pack(&src.0).unwrap(), expected);
    validate(&expected).unwrap();
    restore(&dst.0, &expected).unwrap();
    assert_eq!(mode(&dst.0.join("a")), 0o700);
    assert_eq!(mode(&dst.0.join("a.")), 0o700);
    assert_eq!(mode(&dst.0.join("a/b")), 0o600);
    assert_eq!(pack(&dst.0).unwrap(), expected);
    assert!(restore(&dst.0, &wire(&[(1, b"a.", b"changed")])).is_err());
    assert_eq!(fs::read(dst.0.join("a.")).unwrap(), b"shell");
}

#[test]
fn reject_invalid_records_before_the_first_write() {
    let dst = Private::new();
    let valid = wire(&[(0, b"a", b""), (1, b"a/file", b"content")]);
    let reject = |bytes: &[u8]| {
        assert!(validate(bytes).is_err());
        assert!(restore(&dst.0, bytes).is_err());
        assert!(fs::read_dir(&dst.0).unwrap().next().is_none());
    };
    for end in 0..valid.len() {
        reject(&valid[..end]);
    }
    for (index, replacement) in [(6, b'2'), (11, 3), (12, 3), (13, 255), (15, 1)] {
        let mut bad = valid.clone();
        bad[index] = replacement;
        reject(&bad);
    }
    let mut extra = valid;
    extra.push(0);
    reject(&extra);
    reject(&wire(&[(0, b"a", b""), (1, b"a", b"")]));
    reject(&wire(&[(1, b"z", b""), (1, b"a", b"")]));
    reject(&wire(&[(1, b"a", b""), (1, b"a/b", b"")]));
    reject(&wire(&[(0, b"a", b""), (1, b"a/b/c", b"")]));
    reject(&wire(&[(1, b"a", b""), (0, b"z", b"nonempty")]));
    reject(&wire(&[(0, b"services.nith", b"")]));
}

#[test]
fn reject_noncanonical_or_unsafe_paths() {
    let names: &[&[u8]] = &[
        b"",
        b"/x",
        b".",
        b"..",
        b"../x",
        b"dir/",
        b"dir/./x",
        b"dir//x",
        b"dir/../x",
        b"x\x00y",
        b"tab\t",
        b"x\n",
        b"\x7f",
        b"\xc2\x9f",
        b"\xff",
    ];
    for name in names {
        assert!(validate(&wire(&[(1, name, b"")])).is_err(), "{name:?}");
    }
    let src = Private::new();
    for name in [OsStr::new("x\ry"), OsStr::from_bytes(b"bad\xff")] {
        let path = src.0.join(name);
        File::create(&path).unwrap();
        assert!(pack(&src.0).is_err());
        fs::remove_file(path).unwrap();
    }
}

#[test]
fn path_limits_are_in_bytes_and_include_slashes() {
    let tree = |parts: &[String]| {
        let mut names = Vec::new();
        for n in 1..=parts.len() {
            names.push(parts[..n].join("/"));
        }
        let entries = names
            .iter()
            .map(|name| (0, name.as_bytes(), b"".as_slice()))
            .collect::<Vec<_>>();
        wire(&entries)
    };
    validate(&tree(&["x".repeat(255)])).unwrap();
    assert!(validate(&tree(&["ю".repeat(128)])).is_err());
    validate(&tree(&vec!["x".to_string(); 16])).unwrap();
    assert!(validate(&tree(&vec!["x".to_string(); 17])).is_err());
    let mut parts = vec!["x".repeat(204); 5];
    validate(&tree(&parts)).unwrap();
    parts[4].push('x');
    assert!(validate(&tree(&parts)).is_err());
}

#[test]
fn reject_links_pipes_and_sockets() {
    let src = Private::new();
    let outside = Private::new();
    let foreign = outside.0.join("canary");
    fs::write(&foreign, b"keep").unwrap();
    let path = src.0.join("f");
    for destination in [&outside.0, &foreign] {
        symlink(destination, &path).unwrap();
        assert!(pack(&src.0).is_err());
        fs::remove_file(&path).unwrap();
    }
    fs::hard_link(&foreign, &path).unwrap();
    assert!(pack(&src.0).is_err());
    fs::remove_file(&path).unwrap();
    assert!(Command::new("mkfifo")
        .arg(&path)
        .status()
        .unwrap()
        .success());
    assert!(pack(&src.0).is_err());
    fs::remove_file(&path).unwrap();
    let _socket = UnixListener::bind(&path).unwrap();
    assert!(pack(&src.0).is_err());
    assert_eq!(fs::read(foreign).unwrap(), b"keep");
}

#[test]
fn require_private_root_without_symlinks_in_any_component() {
    let src = Private::new();
    let target = src.0.join("real");
    fs::DirBuilder::new().mode(0o700).create(&target).unwrap();
    let subdir = target.join("subdir");
    fs::DirBuilder::new().mode(0o700).create(&subdir).unwrap();
    let alias = src.0.join("link");
    symlink(&target, &alias).unwrap();
    for path in [
        alias.clone(),
        alias.join("subdir"),
        target.join("../real/subdir"),
    ] {
        assert!(pack(&path).is_err());
        assert!(restore(&path, &wire(&[(1, b"a", b"")])).is_err());
    }
    fs::set_permissions(&subdir, fs::Permissions::from_mode(0o750)).unwrap();
    assert!(pack(&subdir).is_err());
    assert!(restore(&subdir, &wire(&[(1, b"a", b"")])).is_err());
    assert!(fs::read_dir(&subdir).unwrap().next().is_none());
}

#[test]
fn count_limit_includes_empty_directories() {
    let src = Private::new();
    for n in 0..512 {
        File::create(src.0.join(n.to_string())).unwrap();
    }
    let full = pack(&src.0).unwrap();
    validate(&full).unwrap();
    assert_eq!(&full[8..12], &512u32.to_be_bytes());
    fs::create_dir(src.0.join("dir")).unwrap();
    assert!(pack(&src.0).is_err());
    let mut over = full;
    over[8..12].copy_from_slice(&513u32.to_be_bytes());
    over.extend_from_slice(&wire(&[(0, b"z", b"")])[12..]);
    assert!(validate(&over).is_err());
}

#[test]
fn byte_limit_includes_wire_overhead_and_caps_the_service_draft() {
    let src = Private::new();
    assert_eq!(MAX, 16 * 1024 * 1024);
    let path = src.0.join("x");
    let file = File::create(&path).unwrap();
    let limit = MAX - wire(&[(1, b"x", b"")]).len();
    file.set_len(limit as u64).unwrap();
    let mut full = pack(&src.0).unwrap();
    assert_eq!(full.len(), MAX);
    validate(&full).unwrap();
    full[15..19].copy_from_slice(&((limit + 1) as u32).to_be_bytes());
    full.push(0);
    assert!(validate(&full).is_err());
    drop(full);
    file.set_len((limit + 1) as u64).unwrap();
    assert!(pack(&src.0).is_err());
    fs::remove_file(path).unwrap();
    let draft = File::create(src.0.join("services.nith")).unwrap();
    draft.set_len(2 << 20).unwrap();
    let mut exact = pack(&src.0).unwrap();
    validate(&exact).unwrap();
    draft.set_len((2 << 20) + 1).unwrap();
    assert!(pack(&src.0).is_err());
    exact[15..19].copy_from_slice(&((2u32 << 20) + 1).to_be_bytes());
    exact.push(0);
    assert!(validate(&exact).is_err());
}
