//! Single-object verification shared by the installer and the host build cache.
//! The caller owns an exclusive staging directory. Never parse an unverified NAR.
mod spool;

use crate::{decode, nar, narinfo::VerifiedNarInfo};
use std::fs::{File, OpenOptions};
use std::io::{self, BufReader};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};

const IN_MEMORY: u64 = 1 << 20;
pub(crate) const O_NOFOLLOW: i32 = if cfg!(target_arch = "aarch64") {
    1 << 15
} else {
    1 << 17
};
pub(crate) const O_NONBLOCK: i32 = 1 << 11;

fn err(e: io::Error) -> String {
    e.to_string()
}

pub(crate) fn input(file: &Path, kind: &str, limit: u64) -> Result<(File, u64), String> {
    match file.symlink_metadata() {
        Err(e) if e.kind() == io::ErrorKind::NotFound => {
            return Err(format!(
                "local cache miss: cannot read {kind} {}: {e}",
                file.display()
            ));
        }
        Err(e) => return Err(format!("cannot inspect {kind} {}: {e}", file.display())),
        Ok(meta) if !meta.is_file() => {
            return Err(format!(
                "expected regular file for {kind}: {}",
                file.display()
            ));
        }
        Ok(_) => {}
    }
    let stream = OpenOptions::new()
        .read(true)
        .custom_flags(O_NOFOLLOW | O_NONBLOCK)
        .open(file)
        .map_err(err)?;
    let stat = stream.metadata().map_err(err)?;
    if !stat.is_file() || stat.len() > limit {
        return Err(format!("invalid input type or length: {}", file.display()));
    }
    Ok((stream, stat.len()))
}

fn encoded_reader(
    file: &Path,
    info: &VerifiedNarInfo,
    max_encoded: u64,
) -> Result<BufReader<File>, String> {
    let (encoded, size) = input(file, "archive", max_encoded)?;
    if size != info.file_size || size == 0 {
        return Err(format!(
            "invalid zstd stream or NarSize: {} (archive FileSize mismatch)",
            file.display()
        ));
    }
    Ok(BufReader::with_capacity(128 << 10, encoded))
}

/// Authenticate both the transport and signed NAR stream. Do not write a spool
/// or interpret the archive as a filesystem during a read-only cache probe.
pub(crate) fn check(file: &Path, info: &VerifiedNarInfo, max_encoded: u64) -> Result<(), String> {
    let source = encoded_reader(file, info, max_encoded)?;
    decode::verified(source, io::sink(), info)
        .map_err(|reason| format!("{}: {reason}", file.display()))
}

pub(crate) fn extract(
    file: &Path,
    info: &VerifiedNarInfo,
    max_encoded: u64,
    dest: &Path,
    sync: bool,
) -> Result<PathBuf, String> {
    let failure = |reason: String| format!("{}: {reason}", file.display());
    let source = encoded_reader(file, info, max_encoded)?;
    if info.nar_size <= IN_MEMORY {
        // Keep small objects cheap. The decoder enforces the signed size
        // before writing, so this allocation cannot grow past the limit.
        let mut bytes = Vec::with_capacity(info.nar_size as usize);
        decode::verified(source, &mut bytes, info).map_err(failure)?;
        return unpack(bytes.as_slice(), dest, info.nar_size, sync);
    }

    // Large objects need staging space on the output filesystem, independent
    // of process address space. Release verified segments during extraction.
    let path = dest
        .parent()
        .ok_or("missing staging directory")?
        .join(".nit-spool");
    let mut spool = spool::Spool::new(path, info.nar_size);
    decode::verified(source, &mut spool, info).map_err(failure)?;
    unpack(spool.reader().map_err(err)?, dest, info.nar_size, sync)
}

fn unpack(reader: impl io::Read, dest: &Path, size: u64, sync: bool) -> Result<PathBuf, String> {
    if sync {
        nar::extract_with_sync(reader, dest, size, true)
    } else {
        nar::extract(reader, dest, size)
    }
    .map_err(err)
}
