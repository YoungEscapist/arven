//! Single-record build cache operations must work without a store, catalogue or Nix CLI.
#![cfg(feature = "build-cache")]

use std::fs;
use std::os::unix::fs::{symlink, DirBuilderExt};
use std::path::PathBuf;
use std::process::{Command, Output};
use std::sync::atomic::{AtomicUsize, Ordering};

const RECORD: &str = include_str!("fixtures/ripgrep/i2fnvbk2zf0ja5aqqg18gygfkv001y9m.narinfo");
const PATH: &str = "/nix/store/i2fnvbk2zf0ja5aqqg18gygfkv001y9m-gcc-16.2.0-libgcc";
const META: &str = "signed record.narinfo";
const ARCHIVE: &str = "input.nar.zst";
const OUTPUT: &str = "new output";

struct Temp(PathBuf);

impl Temp {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let id = NEXT.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!("nit-cache-{}-{id}", std::process::id()));
        fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
        let temp = Self(dir);
        fs::write(temp.0.join(META), RECORD).unwrap();
        temp
    }

    fn cache(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_nit"))
            .current_dir(&self.0)
            .env_clear()
            .env("PATH", "")
            .arg("cache")
            .args(args)
            .output()
            .unwrap()
    }

    fn info(&self, path: &str) -> Output {
        self.cache(&["info", "--path", path, "--metadata", META])
    }

    fn unpack(&self) -> Output {
        self.cache(&[
            "unpack",
            "--path",
            PATH,
            "--metadata",
            META,
            "--archive",
            ARCHIVE,
            "--output",
            OUTPUT,
        ])
    }
}

impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn rejected(result: Output) {
    assert_eq!(result.status.code(), Some(2), "{result:?}");
    assert!(result.stdout.is_empty(), "{result:?}");
    assert!(!result.stderr.is_empty());
}

#[test]
fn info_is_one_exact_row_without_closure_or_archives() {
    let tmp = Temp::new();
    let fields = [
        "StorePath",
        "NarHash",
        "NarSize",
        "Compression",
        "URL",
        "FileHash",
        "FileSize",
    ];
    // Include both a package with dependencies and one without References.
    for record in [
        RECORD,
        include_str!("fixtures/ripgrep/y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p.narinfo"),
    ] {
        fs::write(tmp.0.join(META), record).unwrap();
        let values = fields.map(|name| {
            record
                .lines()
                .find_map(|line| {
                    let (key, value) = line.split_once(": ")?;
                    (key == name).then_some(value)
                })
                .unwrap()
        });
        let result = tmp.info(values[0]);
        assert!(result.status.success(), "{result:?}");
        assert_eq!(result.stdout, format!("{}\n", values.join("\t")).as_bytes());
        assert_eq!(fs::read_dir(&tmp.0).unwrap().count(), 1);
    }
}

#[test]
fn rejects_metadata_substitution_and_invalid_signature() {
    let tmp = Temp::new();
    rejected(tmp.info(&format!("{PATH}-other")));
    let metadata = tmp.0.join(META);
    for bad in [
        RECORD.replace("cache.nixos.org-1:F", "cache.nixos.org-1:G"),
        RECORD.replace("NarSize: 202344", "NarSize: 202352"),
        RECORD.replace("FileSize: 95678", "FileSize: 0"),
        RECORD.replace("URL: nar/", "URL: ../"),
        format!("{RECORD}StorePath: {PATH}\n"),
        RECORD[..RECORD.len() - 15].to_owned(),
    ] {
        assert_ne!(bad, RECORD);
        fs::write(&metadata, bad).unwrap();
        rejected(tmp.info(PATH));
    }
    fs::remove_file(&metadata).unwrap();
    fs::write(tmp.0.join("real"), RECORD).unwrap();
    symlink("real", metadata).unwrap();
    rejected(tmp.info(PATH));
    assert_eq!(fs::read_to_string(tmp.0.join("real")).unwrap(), RECORD);
}

#[test]
fn info_rejects_repeated_missing_and_unrelated_options() {
    let tmp = Temp::new();
    rejected(tmp.cache(&["info", "--metadata", META]));
    rejected(tmp.cache(&["info", "--path", PATH]));
    rejected(tmp.cache(&["unpack", "--path", PATH, "--metadata", META]));
    let info = ["info", "--path", PATH, "--metadata", META];
    for tail in [
        &["--path", PATH][..],
        &["--metadata", META],
        &["--archive", ARCHIVE],
        &["--output", OUTPUT],
        &["extra"],
    ] {
        rejected(tmp.cache(&[&info[..], tail].concat()));
    }
    assert_eq!(fs::read_dir(&tmp.0).unwrap().count(), 1);
}

#[test]
fn failed_unpack_never_publishes_or_leaves_a_partial_directory() {
    let tmp = Temp::new();
    let archive = tmp.0.join(ARCHIVE);
    let output = tmp.0.join(OUTPUT);
    rejected(tmp.unpack());
    for length in [0, 4, 95677, 95678, 95679] {
        let data = vec![0x42; length];
        fs::write(&archive, &data).unwrap();
        rejected(tmp.unpack());
        assert!(output.symlink_metadata().is_err());
        assert_eq!(fs::read(&archive).unwrap(), data);
        assert_eq!(fs::read_dir(&tmp.0).unwrap().count(), 2);
    }
    fs::remove_file(&archive).unwrap();
    symlink(META, &archive).unwrap();
    rejected(tmp.unpack());
    assert!(archive.is_symlink());
    assert_eq!(fs::read_to_string(tmp.0.join(META)).unwrap(), RECORD);
    assert_eq!(fs::read_dir(&tmp.0).unwrap().count(), 2);
}

#[test]
fn existing_objects_and_dangling_output_links_are_preserved() {
    let tmp = Temp::new();
    let output = tmp.0.join(OUTPUT);
    fs::write(tmp.0.join(ARCHIVE), vec![0u8; 95678]).unwrap();
    fs::create_dir(&output).unwrap();
    fs::write(output.join("object"), b"keep").unwrap();
    rejected(tmp.unpack());
    assert_eq!(fs::read(output.join("object")).unwrap(), b"keep");
    assert_eq!(fs::read_dir(&output).unwrap().count(), 1);
    fs::rename(&output, tmp.0.join("old")).unwrap();
    symlink("missing", &output).unwrap();
    rejected(tmp.unpack());
    assert_eq!(fs::read_link(&output).unwrap(), PathBuf::from("missing"));
    assert!(tmp.0.join("missing").symlink_metadata().is_err());
    assert_eq!(fs::read_dir(&tmp.0).unwrap().count(), 4);
}
