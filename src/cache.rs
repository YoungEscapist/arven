//! Host-side cache objects for building an image. An object by itself is
//! not a package profile and its dependencies may be absent.

use crate::{
    archive, install,
    narinfo::{self, VerifiedNarInfo},
};
use std::collections::BTreeMap;
use std::fs;
use std::io::{self, Read, Write};
use std::os::unix::fs::DirBuilderExt;
use std::path::{Path, PathBuf};

pub(crate) const USAGE: &str = "\
  nit cache info --path STORE_PATH --metadata FILE.narinfo
  nit cache unpack --path STORE_PATH --metadata FILE.narinfo --archive FILE.nar.zst --output NEW_DIR";

const MAX_ENCODED: u64 = 256 << 20;
const MAX_METADATA: u64 = 65536;

fn err(e: io::Error) -> String {
    e.to_string()
}

fn read_record(path: &str, metadata: &Path) -> Result<VerifiedNarInfo, String> {
    let (file, length) = archive::input(metadata, "metadata", MAX_METADATA)?;
    let mut data = Vec::new();
    file.take(MAX_METADATA + 1)
        .read_to_end(&mut data)
        .map_err(err)?;
    if data.len() as u64 != length {
        return Err("metadata size changed".into());
    }
    let info = narinfo::verify(path, &data)?;
    if info.file_size > MAX_ENCODED || info.nar_size > install::MAX_IMAGE || info.nar_size % 8 != 0
    {
        return Err("unsupported cache object size".into());
    }
    Ok(info)
}

fn describe(info: &VerifiedNarInfo) -> Result<(), String> {
    writeln!(
        io::stdout().lock(),
        "{}\t{}\t{}\t{}\t{}\t{}\t{}",
        info.path,
        info.nar_hash,
        info.nar_size,
        info.compression,
        info.url,
        info.file_hash,
        info.file_size
    )
    .map_err(err)
}

struct Scratch(PathBuf);

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn unpack(record: &VerifiedNarInfo, file: &Path, dest: &Path) -> Result<(), String> {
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
    let stage = parent.join(format!(".nit-cache-{}", std::process::id()));
    fs::DirBuilder::new()
        .mode(0o700)
        .create(&stage)
        .map_err(err)?;
    let scratch = Scratch(stage);
    let new = scratch.0.join("result");
    archive::extract(file, record, MAX_ENCODED, &new, false)?;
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
    let record = read_record(option("--path")?, Path::new(option("--metadata")?))?;
    if op == "info" {
        return describe(&record);
    }
    unpack(
        &record,
        Path::new(option("--archive")?),
        Path::new(option("--output")?),
    )
}
