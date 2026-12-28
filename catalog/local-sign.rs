//! Local publisher for a disposable catalogue. The owner must trust the
//! producer and the private output parent. No long-term key is generated.
#[path = "../src/catalog.rs"]
pub mod catalog;

use std::ffi::{c_char, c_int, c_long, c_uint, c_void, CStr, CString};
use std::fs::File;
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, FromRawFd, RawFd};
use std::os::unix::ffi::OsStrExt;
use std::path::Path;
use std::process::ExitCode;

#[link(name = "sodium")]
unsafe extern "C" {
    fn sodium_init() -> c_int;
    fn sodium_mlock(address: *mut c_void, len: usize) -> c_int;
    fn sodium_memzero(address: *mut c_void, len: usize);
    fn sodium_munlock(address: *mut c_void, len: usize) -> c_int;
    fn crypto_sign_ed25519_keypair(public: *mut u8, secret: *mut u8) -> c_int;
    fn crypto_sign_ed25519_detached(
        signature: *mut u8,
        size: *mut u64,
        message: *const u8,
        len: u64,
        secret: *const u8,
    ) -> c_int;
    fn crypto_sign_ed25519_verify_detached(
        signature: *const u8,
        message: *const u8,
        len: u64,
        public: *const u8,
    ) -> c_int;
}

fn sign(data: &[u8]) -> io::Result<([u8; 32], [u8; 64])> {
    let mut public = [0; 32];
    const SECRET_BYTES: usize = 64;
    let mut secret = [0u8; SECRET_BYTES];
    let mut signature = [0; 64];
    let mut size = 0u64;
    let key = secret.as_mut_ptr();
    let len = data.len() as u64;
    // SAFETY: byte counts match the Ed25519 ABI. No early returns or Rust
    // callbacks between key generation and wiping the locked buffer.
    unsafe {
        if sodium_init() < 0 || sodium_mlock(key.cast(), SECRET_BYTES) != 0 {
            return Err(io::Error::other("cannot initialize locked key storage"));
        }
        let ok = crypto_sign_ed25519_keypair(public.as_mut_ptr(), key) == 0
            && crypto_sign_ed25519_detached(
                signature.as_mut_ptr(),
                &mut size,
                data.as_ptr(),
                len,
                key,
            ) == 0;
        sodium_memzero(key.cast(), SECRET_BYTES);
        if sodium_munlock(key.cast(), SECRET_BYTES) != 0
            || !ok
            || size != 64
            || crypto_sign_ed25519_verify_detached(
                signature.as_ptr(),
                data.as_ptr(),
                len,
                public.as_ptr(),
            ) != 0
        {
            return Err(io::Error::other("local signing failed"));
        }
    }
    Ok((public, signature))
}

#[cfg(not(all(
    target_os = "linux",
    any(target_arch = "x86_64", target_arch = "aarch64")
)))]
compile_error!("this publisher targets Linux x86_64 and aarch64");

unsafe extern "C" {
    fn syscall(nr: c_long, ...) -> c_long;
    fn mkdirat(dir: c_int, name: *const c_char, mode: c_uint) -> c_int;
    fn unlinkat(dir: c_int, name: *const c_char, flags: c_int) -> c_int;
    fn renameat2(
        old: c_int,
        source: *const c_char,
        new: c_int,
        dest: *const c_char,
        flags: c_uint,
    ) -> c_int;
}

const CWD: RawFd = -100;
const NEW_FILE: u64 = 0o1 | 0o100 | 0o200; // O_WRONLY | O_CREAT | O_EXCL
const READ: u64 = 0o4000; // O_RDONLY | O_NONBLOCK, including on a substituted FIFO
const PATH_ONLY: u64 = 0o10000000; // O_PATH

fn open(dir: RawFd, name: &CStr, flags: u64) -> io::Result<File> {
    const SYS_OPENAT2: c_long = 437;
    const CLOEXEC: u64 = 0o2000000;
    const NO_SYMLINKS: u64 = 4;
    // Linux struct open_how consists of three u64 fields. Refuse symlinks
    // in the parent components as well as in the final component.
    let how = [
        flags | CLOEXEC,
        if flags == NEW_FILE { 0o600 } else { 0 },
        NO_SYMLINKS,
    ];
    // SAFETY: name and how are live through the call. A successful syscall
    // returns a new file descriptor owned by this process.
    unsafe {
        let fd = syscall(
            SYS_OPENAT2,
            dir as c_long,
            name.as_ptr(),
            how.as_ptr(),
            size_of_val(&how),
        );
        if fd < 0 {
            Err(io::Error::last_os_error())
        } else {
            Ok(File::from_raw_fd(fd as RawFd))
        }
    }
}

fn input(path: &Path) -> io::Result<Vec<u8>> {
    let file = open(CWD, &CString::new(path.as_os_str().as_bytes())?, READ)?;
    let meta = file.metadata()?;
    let limit = catalog::MAX_BYTES as u64;
    if !meta.is_file() || meta.len() > limit {
        return Err(io::Error::other("expected regular index of at most 1 MiB"));
    }
    let mut data = Vec::new();
    file.take(limit + 1).read_to_end(&mut data)?;
    if data.len() as u64 != meta.len() {
        return Err(io::Error::other("index length changed"));
    }
    let text = std::str::from_utf8(&data).map_err(io::Error::other)?;
    catalog::parse(text).map_err(io::Error::other)?;
    Ok(data)
}

fn publish(data: &[u8], destination: &Path) -> io::Result<()> {
    let file = destination
        .file_name()
        .ok_or_else(|| io::Error::other("expected a new directory"))?;
    let name = CString::new(file.as_bytes())?;
    let base = destination.parent().unwrap().as_os_str().as_bytes();
    let parent = open(
        CWD,
        &CString::new(if base.is_empty() { b"." } else { base })?,
        READ,
    )?;
    let fd = parent.as_raw_fd();
    match open(fd, &name, PATH_ONLY) {
        Ok(_) => return Err(io::Error::from(io::ErrorKind::AlreadyExists)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => (),
        Err(e) => return Err(e),
    }
    let (public, signature) = sign(data)?;
    let nonce = u128::from_le_bytes(public[..16].try_into().unwrap());
    let stage = CString::new(format!(".local-sign-{nonce:032x}"))?;
    // SAFETY: fd pins the parent and both single-component names are C strings.
    if unsafe { mkdirat(fd, stage.as_ptr(), 0o700) } != 0 {
        return Err(io::Error::last_os_error());
    }
    let files = [
        (c"index.tsv", data),
        (c"index.pub", &public),
        (c"index.sig", &signature),
    ];
    let result = (|| {
        let dir = open(fd, &stage, READ)?;
        for (leaf, bytes) in files {
            let mut out = open(dir.as_raw_fd(), leaf, NEW_FILE)?;
            out.write_all(bytes)?;
            out.sync_all()?;
        }
        dir.sync_all()?;
        // SAFETY: publish all three files together with RENAME_NOREPLACE.
        if unsafe { renameat2(fd, stage.as_ptr(), fd, name.as_ptr(), 1) } != 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    })();
    if result.is_err() {
        // Only the fresh staging directory and the three fixed names are ours.
        if let Ok(dir) = open(fd, &stage, READ) {
            for (leaf, _) in files {
                unsafe {
                    unlinkat(dir.as_raw_fd(), leaf.as_ptr(), 0);
                }
            }
        }
        unsafe {
            unlinkat(fd, stage.as_ptr(), 0x200);
        } // AT_REMOVEDIR
    }
    result
}

fn run() -> io::Result<()> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let [source, dest] = args.as_slice() else {
        return Err(io::Error::other("usage: local-sign INPUT.tsv NEW_DIR"));
    };
    publish(&input(Path::new(source))?, Path::new(dest))
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("local-sign: {error}");
            ExitCode::from(2)
        }
    }
}
