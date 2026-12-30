#[path = "../src/nar.rs"]
mod nar;

use std::ffi::OsStr;
use std::fs::{self, DirBuilder, Permissions};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{symlink, DirBuilderExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};

struct Temp(PathBuf);

impl Temp {
    fn new() -> Temp {
        // The extraction parent must be trusted, without concurrent writers.
        static SEQ: AtomicUsize = AtomicUsize::new(0);
        let id = SEQ.fetch_add(1, Ordering::Relaxed);
        let path = std::env::temp_dir().join(format!("nit-nar-{}-{id}", std::process::id()));
        DirBuilder::new().mode(0o700).create(&path).unwrap();
        Temp(path)
    }
}

impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn field(data: &[u8]) -> Vec<u8> {
    let mut result = (data.len() as u64).to_le_bytes().to_vec();
    result.extend_from_slice(data);
    result.resize(result.len().next_multiple_of(8), 0);
    result
}

fn fields(parts: &[&[u8]]) -> Vec<u8> {
    parts.iter().flat_map(|bytes| field(bytes)).collect()
}

fn archive(node: &[u8]) -> Vec<u8> {
    [field(b"nix-archive-1"), node.to_vec()].concat()
}

fn dir(entries: &[(&[u8], &[u8])]) -> Vec<u8> {
    let mut data = fields(&[b"(", b"type", b"directory"]);
    for (name, node) in entries {
        data.extend(fields(&[b"entry", b"(", b"name", name, b"node"]));
        data.extend_from_slice(node);
        data.extend(field(b")"));
    }
    data.extend(field(b")"));
    data
}

fn regular(data: &[u8]) -> Vec<u8> {
    fields(&[b"(", b"type", b"regular", b"contents", data, b")"])
}

fn link(target: &[u8]) -> Vec<u8> {
    fields(&[b"(", b"type", b"symlink", b"target", target, b")"])
}

fn reject(dest: &Path, input: &[u8], size: u64) {
    nar::inspect(input, size, |_, reader| {
        std::io::copy(reader, &mut std::io::sink()).map(|_| ())
    })
    .unwrap_err();
    nar::extract(input, dest, size).unwrap_err();
    assert_eq!(
        dest.symlink_metadata().unwrap_err().kind(),
        std::io::ErrorKind::NotFound
    );
}

fn mode(path: &Path) -> u32 {
    path.metadata().unwrap().permissions().mode() & 0o7777
}

#[test]
fn short_reads_stream_contents_before_the_end() {
    struct Chunks<'a> {
        remaining: &'a [u8],
        output: PathBuf,
        saw_progress: bool,
    }

    impl std::io::Read for Chunks<'_> {
        fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
            if !self.remaining.is_empty() && !self.saw_progress {
                self.saw_progress = self.output.metadata().is_ok_and(|meta| meta.len() > 0);
            }
            let n = 127.min(buf.len());
            self.remaining.read(&mut buf[..n])
        }
    }

    let tmp = Temp::new();
    let dest = tmp.0.join("file");
    let bytes = vec![255; 128 * 1024 + 3];
    let input = archive(&regular(&bytes));
    let mut reader = Chunks {
        remaining: &input,
        output: dest.join("object"),
        saw_progress: false,
    };
    let path = nar::extract(&mut reader, &dest, input.len() as u64).unwrap();
    assert!(reader.saw_progress);
    assert_eq!(fs::read(path).unwrap(), bytes);
}

#[test]
fn roots_and_modes() {
    let tmp = Temp::new();
    let dest = tmp.0.join("file");
    let bytes = [0, 1, 2];
    let input = archive(&regular(&bytes));
    let path = nar::extract(input.as_slice(), &dest, input.len() as u64).unwrap();
    assert_eq!(path, dest.join("object"));
    assert_eq!(mode(&dest), 0o700);
    assert_eq!(mode(&path), 0o644);
    assert_eq!(fs::read(path).unwrap(), bytes);

    let input = archive(&link(b"/nix/store/missing"));
    let path = nar::extract(input.as_slice(), &tmp.0.join("link"), input.len() as u64).unwrap();
    assert_eq!(
        fs::read_link(path).unwrap(),
        Path::new("/nix/store/missing")
    );

    let exe = fields(&[
        b"(",
        b"type",
        b"regular",
        b"executable",
        b"",
        b"contents",
        b"",
        b")",
    ]);
    let input = archive(&dir(&[(b"x", &exe), (b"\xff", &link(b"../x"))]));
    for (name, sync) in [("tree", false), ("synced", true)] {
        let root = nar::extract_with_sync(
            input.as_slice(),
            &tmp.0.join(name),
            input.len() as u64,
            sync,
        )
        .unwrap();
        assert_eq!(mode(&root), 0o755);
        assert_eq!(mode(&root.join("x")), 0o755);
        assert_eq!(
            fs::read_link(root.join(OsStr::from_bytes(b"\xff"))).unwrap(),
            Path::new("../x")
        );
    }
}

#[test]
fn existing_directory_or_link_is_never_reused() {
    let tmp = Temp::new();
    let data = archive(&regular(b"new"));
    let dir = tmp.0.join("existing");
    fs::create_dir(&dir).unwrap();
    fs::write(dir.join("object"), b"original").unwrap();
    let link = tmp.0.join("link");
    symlink(&dir, &link).unwrap();
    for dest in [&dir, &link] {
        let error = nar::extract(data.as_slice(), dest, data.len() as u64).unwrap_err();
        assert_eq!(error.kind(), std::io::ErrorKind::AlreadyExists);
    }
    assert_eq!(fs::read(dir.join("object")).unwrap(), b"original");
    assert_eq!(fs::read_link(link).unwrap(), dir);
}

#[test]
fn traversal_duplicate_and_unsorted_names() {
    let tmp = Temp::new();
    let dest = tmp.0.join("stage");
    let file = regular(b"data");
    let outside = tmp.0.join("outside");
    fs::create_dir(&outside).unwrap();
    fs::write(outside.join("keep"), b"safe").unwrap();
    let redirect = link(outside.as_os_str().as_bytes());
    for name in [
        b"".as_slice(),
        b".",
        b"..",
        b"/abs",
        b"a/b",
        b"n\0x",
        &[b'a'; 256],
    ] {
        let input = archive(&dir(&[(name, &file)]));
        reject(&dest, &input, input.len() as u64);
    }
    for name in [b"a".as_slice(), b"b", b"b/x"] {
        let input = archive(&dir(&[(b"b", &redirect), (name, &file)]));
        reject(&dest, &input, input.len() as u64);
    }
    assert_eq!(fs::read(outside.join("keep")).unwrap(), b"safe");
    assert!(!outside.join("x").exists());
}

#[test]
fn malformed_or_oversized_input_leaves_no_tree() {
    let tmp = Temp::new();
    let dest = tmp.0.join("stage");
    let mut data = archive(&regular(b"hello"));
    let size = data.len() as u64;
    for end in 0..data.len() {
        reject(&dest, &data[..end], size);
    }
    for wrong in [size - 8, size + 8, u64::MAX - 7] {
        reject(&dest, &data, wrong);
    }
    data.push(0);
    reject(&dest, &data, size);
    data.extend([0; 7]);
    reject(&dest, &data, size + 8);

    let mut bad_pad = archive(&regular(b"hello"));
    bad_pad[23] = 1;
    let mut bad_length = archive(&regular(b"hello"));
    let pos = bad_length.windows(5).position(|w| w == b"hello").unwrap();
    bad_length[pos - 8..pos].fill(255);
    let mut deep = dir(&[]);
    for _ in 0..129 {
        deep = dir(&[(b"d", &deep)]);
    }
    for input in [
        bad_pad,
        bad_length,
        archive(&deep),
        archive(&link(b"")),
        archive(&link(b"a\0b")),
        archive(&fields(&[b"(", b"type", b"device", b")"])),
        archive(&fields(&[
            b"(",
            b"type",
            b"regular",
            b"executable",
            b"x",
            b"contents",
            b"",
            b")",
        ])),
    ] {
        reject(&dest, &input, input.len() as u64);
    }
}

#[test]
#[ignore = "requires nix-store"]
fn nix_dump_round_trip() {
    fn dump(path: &Path) -> Vec<u8> {
        let out = Command::new("nix-store")
            .arg("--dump")
            .arg(path)
            .output()
            .unwrap();
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        out.stdout
    }
    let tmp = Temp::new();
    let src = tmp.0.join("source");
    fs::create_dir_all(src.join("bin")).unwrap();
    fs::create_dir(src.join("empty")).unwrap();
    fs::write(src.join("bin/run"), b"fixture only").unwrap();
    fs::set_permissions(src.join("bin/run"), Permissions::from_mode(0o755)).unwrap();
    fs::write(src.join(OsStr::from_bytes(b"\xff")), [0, 255, 0, 127]).unwrap();
    symlink("../empty", src.join("bin/link")).unwrap();
    symlink("/nix/store/missing", src.join("absolute")).unwrap();
    let data = dump(&src);
    let path = nar::extract(data.as_slice(), &tmp.0.join("out"), data.len() as u64).unwrap();
    assert_eq!(dump(&path), data);
}
