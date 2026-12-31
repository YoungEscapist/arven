//! Queue a private, bounded snapshot of /home/demo. Only PID 1's finalizer
//! can attach the sending process to the host port, after stopping services.
mod payload;

use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{FileTypeExt, MetadataExt, OpenOptionsExt};
use std::path::Path;

const ROOT: &str = "/home/demo";
const SEED: &str = "/etc/nixith/home.seed";
const QUEUE: &str = "/run/user/1000/home.saved";
const PORT: &str = "/dev/vport0p1";
const ID: &str = "/sys/class/virtio-ports/vport0p1/name";
const NOFOLLOW: i32 = if cfg!(target_arch = "aarch64") {
    1 << 15
} else {
    1 << 17
};
const NONBLOCK: i32 = 1 << 11;

#[link(name = "sodium")]
unsafe extern "C" {
    fn sodium_init() -> i32;
    fn crypto_hash_sha256(output: *mut u8, input: *const u8, len: u64) -> i32;
    fn getuid() -> u32;
    fn geteuid() -> u32;
}

fn ensure(ok: bool, message: &'static str) -> io::Result<()> {
    if ok {
        Ok(())
    } else {
        Err(io::Error::other(message))
    }
}

fn hash(data: &[u8]) -> io::Result<String> {
    let mut digest = [0u8; 32];
    // SAFETY: libsodium writes 32 bytes and reads exactly data.len() bytes.
    let ok = unsafe {
        sodium_init() >= 0
            && crypto_hash_sha256(digest.as_mut_ptr(), data.as_ptr(), data.len() as u64) == 0
    };
    ensure(ok, "failed to compute checksum")?;
    Ok(digest.iter().map(|b| format!("{b:02x}")).collect())
}

fn read(path: &Path, uid: u32) -> io::Result<Vec<u8>> {
    let info = path.symlink_metadata()?;
    ensure(
        info.is_file()
            && info.uid() == uid
            && info.nlink() == 1
            && info.mode() & 0o022 == 0
            && info.len() <= payload::MAX as u64 + 8,
        "expected a regular snapshot",
    )?;
    let mut file = File::options()
        .read(true)
        .custom_flags(NOFOLLOW | NONBLOCK)
        .open(path)?;
    let opened = file.metadata()?;
    ensure(
        opened.dev() == info.dev() && opened.ino() == info.ino(),
        "snapshot changed",
    )?;
    // Reading the exact bounded length avoids growing a 16 MiB buffer
    // just to detect EOF. Recheck the opened file, including its timestamps.
    let mut bytes = vec![0; info.len() as usize];
    file.read_exact(&mut bytes)?;
    let end = file.metadata()?;
    ensure(
        end.len() == info.len()
            && end.ctime() == info.ctime()
            && end.ctime_nsec() == info.ctime_nsec()
            && end.nlink() == 1
            && file.read(&mut [0])? == 0,
        "snapshot changed",
    )?;
    Ok(bytes)
}

fn pending() -> io::Result<Option<Vec<u8>>> {
    match read(Path::new(QUEUE), 1000) {
        Ok(data) => {
            payload::validate(&data)?;
            Ok(Some(data))
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}

fn save() -> io::Result<()> {
    ensure(
        pending()?.is_none(),
        "already queued, use home cancel first",
    )?;
    let data = payload::pack(Path::new(ROOT))?;
    let mut file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(QUEUE)?;
    if let Err(e) = file.write_all(&data).and_then(|_| file.sync_all()) {
        let _ = fs::remove_file(QUEUE);
        return Err(e);
    }
    println!(
        "Queued {} bytes. Use off to save, or home cancel to discard.",
        data.len()
    );
    Ok(())
}

fn seed() -> io::Result<(u64, Vec<u8>)> {
    let bytes = read(Path::new(SEED), 0)?;
    let Some((number, data)) = bytes.split_at_checked(8) else {
        return Err(io::Error::other("missing home generation"));
    };
    let number = u64::from_be_bytes(number.try_into().unwrap());
    ensure((number == 0) == data.is_empty(), "invalid home generation")?;
    // Keep the prefix to share the original allocation with restore.
    Ok((number, bytes))
}

fn emit() -> io::Result<()> {
    let device = fs::symlink_metadata(PORT)?;
    let output = fs::metadata("/proc/self/fd/1")?;
    ensure(
        device.file_type().is_char_device()
            && output.file_type().is_char_device()
            && output.rdev() == device.rdev(),
        "only available during VM shutdown",
    )?;
    let mut port = io::stdout().lock();
    if let Some(data) = pending()? {
        writeln!(port, "NIXITH-HOME-1\t{}\t{}", data.len(), hash(&data)?)?;
        port.write_all(&data)?;
    } else {
        writeln!(port, "NIXITH-HOME-SKIP")?;
    }
    port.flush()
}

fn run() -> io::Result<()> {
    // SAFETY: Linux getuid and geteuid have no preconditions or failure cases.
    ensure(
        unsafe { getuid() == 1000 && geteuid() == 1000 },
        "expected demo (UID 1000)",
    )?;
    ensure(
        fs::read_to_string(ID)?.trim_end() == "org.nixith.home",
        "missing home port",
    )?;
    let args: Vec<_> = std::env::args().skip(1).collect();
    ensure(args.len() == 1, "usage: home status | save | cancel")?;
    match args[0].as_str() {
        "save" => save(),
        "status" => {
            let (number, input) = seed()?;
            println!("Loaded generation {number} ({} bytes)", input.len() - 8);
            drop(input);
            match pending()? {
                None => println!("No pending snapshot."),
                Some(bytes) => println!("Queued {} bytes for shutdown.", bytes.len()),
            }
            Ok(())
        }
        "cancel" => {
            fs::remove_file(QUEUE)?;
            println!("Discarded the pending snapshot.");
            Ok(())
        }
        // Never run a restored configuration automatically. The boot script
        // selects the built-in service graph. The draft stays in the home dir.
        "_restore" => {
            let (number, data) = seed()?;
            if number != 0 {
                payload::restore(Path::new(ROOT), &data[8..])?;
            }
            Ok(())
        }
        "_send" => emit(),
        _ => Err(io::Error::other("usage: home status | save | cancel")),
    }
}

fn main() {
    if let Err(error) = run() {
        eprintln!("home: {error}");
        std::process::exit(1);
    }
}
