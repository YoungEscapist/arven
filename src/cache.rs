//! Host-side cache objects for building an image. An object by itself is
//! not a package profile and its dependencies may be absent.
mod decode;

use crate::{install, nar, narinfo};
use std::collections::BTreeMap;
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufReader, Read, Seek, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

pub(crate) const USAGE: &str = "\
  nit cache info --path STORE_PATH --metadata FILE.narinfo
  nit cache unpack --path STORE_PATH --metadata FILE.narinfo --archive FILE.nar.zst --output NEW_DIR";

const MAX_ENCODED: u64 = 256 << 20;
const MAX_METADATA: u64 = 65536;
const O_NOFOLLOW: i32 = if cfg!(target_arch = "aarch64") {
    1 << 15
} else {
    1 << 17
};
const O_NONBLOCK: i32 = 1 << 11;

fn err(e: io::Error) -> String {
    e.to_string()
}

fn input(file: &Path, limit: u64) -> Result<(File, u64), String> {
    if !file.symlink_metadata().map_err(err)?.is_file() {
        return Err(format!("expected a regular file: {}", file.display()));
    }
    let stream = OpenOptions::new()
        .read(true)
        .custom_flags(O_NOFOLLOW | O_NONBLOCK)
        .open(file)
        .map_err(err)?;
    let stat = stream.metadata().map_err(err)?;
    if !stat.is_file() || !(1..=limit).contains(&stat.len()) {
        return Err(format!("invalid input type or length: {}", file.display()));
    }
    Ok((stream, stat.len()))
}

struct Record {
    info: narinfo::VerifiedNarInfo,
    file_size: u64,
    file_hash: String,
}

impl Record {
    fn read(path: &str, metadata: &Path) -> Result<Self, String> {
        let (file, length) = input(metadata, MAX_METADATA)?;
        let mut data = String::new();
        file.take(MAX_METADATA + 1)
            .read_to_string(&mut data)
            .map_err(err)?;
        if data.len() as u64 != length {
            return Err("metadata size changed".into());
        }
        let info = narinfo::verify(path, data.as_bytes())?;
        // The verifier already required unique, canonical fields. Neither
        // encoded attribute substitutes for the signed hash of decoded data.
        let field = |key| {
            data.lines()
                .find_map(|s| s.strip_prefix(key))
                .ok_or("missing cache field")
        };
        let file_hash = field("FileHash: ")?.to_owned();
        let file_size = field("FileSize: ")?
            .parse::<u64>()
            .map_err(|e| e.to_string())?;
        if file_size > MAX_ENCODED || info.nar_size > install::MAX_IMAGE || info.nar_size % 8 != 0 {
            return Err("unsupported cache object size".into());
        }
        Ok(Self {
            info,
            file_size,
            file_hash,
        })
    }

    fn describe(&self) -> Result<(), String> {
        let info = &self.info;
        writeln!(
            io::stdout().lock(),
            "{}\t{}\t{}\t{}\t{}\t{}\t{}",
            info.path,
            info.nar_hash,
            info.nar_size,
            info.compression,
            info.url,
            self.file_hash,
            self.file_size
        )
        .map_err(err)
    }
}

struct Scratch(PathBuf);

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn unpack(record: &Record, archive: &Path, dest: &Path) -> Result<(), String> {
    // The parent is trusted. Even a dangling symlink or an empty directory
    // created between this check and the final rename must survive intact.
    let name = dest.file_name().ok_or("choose a new output directory")?;
    let parent = dest
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let parent = parent.canonicalize().map_err(err)?;
    let output = parent.join(name);
    if output.starts_with("/nix") || output.try_exists().map_err(err)? || output.is_symlink() {
        return Err("output must be new and outside /nix".into());
    }
    let (encoded, size) = input(archive, MAX_ENCODED)?;
    if size != record.file_size {
        return Err("archive FileSize mismatch".into());
    }
    let stage = parent.join(format!(".nit-cache-{}", std::process::id()));
    fs::DirBuilder::new()
        .mode(0o700)
        .create(&stage)
        .map_err(err)?;
    let scratch = Scratch(stage);
    let path = scratch.0.join("spool");
    let mut spool = OpenOptions::new()
        .read(true)
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&path)
        .map_err(err)?;
    fs::remove_file(path).map_err(err)?;
    decode::verified(
        BufReader::with_capacity(128 << 10, encoded),
        &mut spool,
        record,
    )?;
    spool.rewind().map_err(err)?;
    let new = scratch.0.join("result");
    nar::extract(spool, &new, record.info.nar_size).map_err(err)?;
    install::publish(&new, &output).map_err(err)
}

pub(crate) fn run(args: &[String]) -> Result<(), String> {
    let (op, flags) = args.split_first().ok_or(USAGE)?;
    if !matches!((op.as_str(), flags.len()), ("info", 4) | ("unpack", 8)) {
        return Err(USAGE.into());
    }
    let mut options = BTreeMap::new();
    for pair in flags.chunks_exact(2) {
        let (flag, value) = (pair[0].as_str(), pair[1].as_str());
        if !matches!(flag, "--path" | "--metadata" | "--archive" | "--output")
            || value.is_empty()
            || value.starts_with("--")
            || options.insert(flag, value).is_some()
        {
            return Err(USAGE.into());
        }
    }
    let option = |key| options.get(key).copied().ok_or(USAGE);
    let record = Record::read(option("--path")?, Path::new(option("--metadata")?))?;
    if op == "info" {
        return record.describe();
    }
    unpack(
        &record,
        Path::new(option("--archive")?),
        Path::new(option("--output")?),
    )
}
