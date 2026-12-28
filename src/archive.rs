//! Single-object verification shared by the installer and the host build cache.
//! The caller owns an exclusive staging directory. Never parse an unverified NAR.
use crate::{decode, nar, narinfo::VerifiedNarInfo};
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufReader, Seek};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};

const IN_MEMORY: u64 = 1 << 20;
const O_NOFOLLOW: i32 = if cfg!(target_arch = "aarch64") {
    1 << 15
} else {
    1 << 17
};
const O_NONBLOCK: i32 = 1 << 11;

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

pub(crate) fn extract(
    file: &Path,
    info: &VerifiedNarInfo,
    max_encoded: u64,
    dest: &Path,
) -> Result<PathBuf, String> {
    let (encoded, size) = input(file, "archive", max_encoded)?;
    let invalid = |reason: String| {
        format!(
            "invalid zstd stream or NarSize: {} ({reason})",
            file.display()
        )
    };
    if size != info.file_size || size == 0 {
        return Err(invalid("archive FileSize mismatch".into()));
    }
    let source = BufReader::with_capacity(128 << 10, encoded);
    if info.nar_size <= IN_MEMORY {
        // Keep small objects cheap. The decoder enforces the signed size
        // before writing, so this allocation cannot grow past the limit.
        let mut bytes = Vec::with_capacity(info.nar_size as usize);
        decode::verified(source, &mut bytes, info).map_err(invalid)?;
        return nar::extract(bytes.as_slice(), dest, info.nar_size).map_err(err);
    }

    // Large objects need staging space on the output filesystem, independent
    // of process address space. The file dies with this descriptor on error.
    let path = dest
        .parent()
        .ok_or("missing staging directory")?
        .join(".nit-spool");
    let mut spool = OpenOptions::new()
        .read(true)
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&path)
        .map_err(err)?;
    fs::remove_file(path).map_err(err)?;
    decode::verified(source, &mut spool, info).map_err(invalid)?;
    spool.rewind().map_err(err)?;
    nar::extract(spool, dest, info.nar_size).map_err(err)
}
