use crate::nith_access::LIMIT;
use std::fs;
use std::io::Read;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};

pub(super) fn open_input(path: &str) -> std::io::Result<fs::File> {
    // Linux UAPI asm/fcntl.h on ARM64 overrides the generic O_NOFOLLOW.
    #[cfg(target_arch = "aarch64")]
    const O_NOFOLLOW: i32 = 1 << 15;
    #[cfg(target_arch = "x86_64")]
    const O_NOFOLLOW: i32 = 1 << 17;
    const O_NONBLOCK: i32 = 1 << 11;
    fs::OpenOptions::new()
        .read(true)
        .custom_flags(O_NOFOLLOW | O_NONBLOCK)
        .open(path)
}

pub(super) fn read(path: &str, system: bool) -> Result<Vec<u8>, &'static str> {
    let bad = "unavailable or unsafe input file";
    let safe = |meta: &fs::Metadata| {
        meta.is_file()
            && meta.nlink() == 1
            && meta.len() <= LIMIT as u64
            && (!system || (meta.uid() == 0 && meta.mode() & 0o022 == 0))
    };
    let before = fs::symlink_metadata(path).map_err(|_| bad)?;
    if !safe(&before) {
        return Err(bad);
    }
    let mut stream = open_input(path).map_err(|_| bad)?;
    let same = |meta: &fs::Metadata| {
        safe(meta)
            && before.dev() == meta.dev()
            && before.ino() == meta.ino()
            && before.len() == meta.len()
            && before.ctime() == meta.ctime()
            && before.ctime_nsec() == meta.ctime_nsec()
    };
    if !same(&stream.metadata().map_err(|_| bad)?) {
        return Err(bad);
    }
    let mut data = Vec::new();
    stream
        .by_ref()
        .take(LIMIT as u64 + 1)
        .read_to_end(&mut data)
        .map_err(|_| bad)?;
    if data.len() as u64 != before.len() || !same(&stream.metadata().map_err(|_| bad)?) {
        return Err(bad);
    }
    Ok(data)
}
