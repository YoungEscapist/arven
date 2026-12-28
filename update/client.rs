//! x86_64 Linux 7.4 test client. The base system pins the signing key.
//! The update medium can supply bytes, never commands, paths or boot arguments.
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::Path;
use std::process::{Command, ExitCode};

#[cfg(trial_vm)]
mod trial;

const KEY: &[u8; 32] = include_bytes!(env!("UPDATE_VERIFIER_KEY"));
const PARTS: [&str; 5] = ["packages", "boot", "services", "etc", "desktop"];
const MAX_IMAGE: usize = 128 << 20;
const MAX_KERNEL: usize = 32 << 20;
const STAGE: &str = "/run/nixith-update";
const BUNDLE: &str = "/update";
const CACHE: &str = "/var/cache/nixith";

#[link(name = "sodium")]
unsafe extern "C" {
    fn sodium_init() -> i32;
    fn crypto_sign_ed25519_verify_detached(
        signature: *const u8,
        message: *const u8,
        length: u64,
        key: *const u8,
    ) -> i32;
    fn crypto_hash_sha256(digest: *mut u8, data: *const u8, length: u64) -> i32;
}

fn invalid(message: impl std::fmt::Display) -> io::Error {
    io::Error::other(message.to_string())
}

fn read(root: &str, name: &str, max: usize) -> io::Result<Vec<u8>> {
    let path = Path::new(root).join(name);
    // Linux x86_64 O_NOFOLLOW | O_NONBLOCK. A substituted FIFO must not hang.
    let f = OpenOptions::new()
        .read(true)
        .custom_flags(0o400000 | 0o4000)
        .open(&path)
        .map_err(|e| invalid(format!("{name}: {e}")))?;
    let meta = f.metadata()?;
    if !meta.is_file() || meta.len() == 0 || meta.len() > max as u64 {
        return Err(invalid(format!("{name}: invalid type or length")));
    }
    let mut bytes = Vec::with_capacity(meta.len() as usize);
    f.take(max as u64 + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 != meta.len() {
        return Err(invalid(format!("{name}: file length changed")));
    }
    Ok(bytes)
}

fn check(data: &[u8], expected: &str, name: &str) -> io::Result<()> {
    let mut digest = [0u8; 32];
    // SAFETY: libsodium writes 32 bytes and reads exactly data.len() bytes.
    if unsafe { crypto_hash_sha256(digest.as_mut_ptr(), data.as_ptr(), data.len() as u64) } != 0 {
        return Err(invalid("SHA-256 unavailable"));
    }
    let actual: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    if actual != expected {
        return Err(invalid(format!("{name}: digest mismatch")));
    }
    Ok(())
}

fn signed_manifest() -> io::Result<String> {
    let bytes = read(BUNDLE, "manifest", 4096)?;
    let signature: [u8; 64] = read(BUNDLE, "manifest.sig", 64)?
        .try_into()
        .map_err(|_| invalid("invalid signature length"))?;
    // SAFETY: libsodium initialization is idempotent and takes no parameters.
    if unsafe { sodium_init() } < 0 {
        return Err(invalid("libsodium initialization failed"));
    }
    // SAFETY: Ed25519 detached signatures occupy 64 bytes, the public key
    // occupies 32. The authenticated message includes the exact final newline.
    let rc = unsafe {
        crypto_sign_ed25519_verify_detached(
            signature.as_ptr(),
            bytes.as_ptr(),
            bytes.len() as u64,
            KEY.as_ptr(),
        )
    };
    if rc != 0 {
        return Err(invalid("invalid update signature"));
    }
    String::from_utf8(bytes).map_err(invalid)
}

struct Images {
    kernel: Vec<u8>,
    initrd: Vec<u8>,
    #[cfg(trial_vm)]
    metadata: [Vec<u8>; 4],
}

fn verify() -> io::Result<Images> {
    let manifest = signed_manifest()?;
    let mut lines = manifest.split_terminator('\n');
    if !manifest.ends_with('\n') || lines.next() != Some("nixith-update-1") {
        return Err(invalid("unknown update manifest"));
    }
    let mut digest = |field: &str| {
        let Some((key, hash)) = lines.next().and_then(|line| line.split_once('\t')) else {
            return Err(invalid(format!("missing {field}")));
        };
        if field != key
            || hash.len() != 64
            || !hash.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
        {
            return Err(invalid(format!("expected {field} SHA-256")));
        }
        Ok(hash)
    };
    // Retain the checked bytes. A trial write must never reopen untrusted
    // bundle paths after signature and content verification.
    let mut metadata: [Vec<u8>; 4] = std::array::from_fn(|_| Vec::new());
    for (dest, (field, dir, file, max)) in metadata.iter_mut().zip([
        ("base", CACHE, "generation.json", 16384),
        ("current-lock", "/profile", "nit.lock", 1 << 20),
        ("generation", BUNDLE, "generation.json", 16384),
        ("next-lock", BUNDLE, "nit.lock", 1 << 20),
    ]) {
        *dest = read(dir, file, max)?;
        check(dest, digest(field)?, field)?;
    }
    // This delta only replaces the packages image. The unchanged components
    // and kernel must be present in the base cache under their SHA-256 names.
    let kernel_hash = digest("kernel")?;
    let kernel = read(CACHE, kernel_hash, MAX_KERNEL)?;
    check(&kernel, kernel_hash, "kernel")?;
    let mut initrd = Vec::new();
    for field in PARTS {
        let hash = digest(field)?;
        let root = if field == "packages" { BUNDLE } else { CACHE };
        let data = read(root, hash, MAX_IMAGE - initrd.len())?;
        check(&data, hash, field)?;
        initrd.extend_from_slice(&data);
    }
    check(&initrd, digest("initrd")?, "assembled initrd")?;
    if lines.next().is_some() {
        return Err(invalid("unexpected trailing fields"));
    }
    Ok(Images {
        kernel,
        initrd,
        #[cfg(trial_vm)]
        metadata,
    })
}

fn kexec(args: &[&str]) -> io::Result<()> {
    let rc = Command::new("/bin/kexec").env_clear().args(args).status()?;
    if !rc.success() {
        return Err(invalid(format!("guest kexec exited with {rc}")));
    }
    Ok(())
}

fn activate(images: Images) -> io::Result<()> {
    let stage = Path::new(STAGE);
    fs::DirBuilder::new().mode(0o700).create(stage)?;
    let result = (|| {
        use std::io::Write;
        // Never ask kexec-tools to reopen data on the update medium.
        File::create_new(stage.join("kernel"))?.write_all(&images.kernel)?;
        File::create_new(stage.join("initrd"))?.write_all(&images.initrd)?;
        drop(images);
        if fs::read_to_string("/sys/kernel/kexec_loaded")?.trim() != "0" {
            return Err(invalid("another kernel is already staged"));
        }
        kexec(&[
            "-s",
            "-l",
            "/run/nixith-update/kernel",
            "--initrd=/run/nixith-update/initrd",
            "--append=console=ttyS0 quiet panic=1 rdinit=/init nixith.test=1 nixith.updated=1",
        ])?;
        println!("NIXITH-UPDATE-LOADED");
        // On success the second kernel replaces this RAM-only test system.
        let error = kexec(&["-e"])
            .err()
            .unwrap_or_else(|| invalid("kexec returned"));
        kexec(&["-s", "-u"])?;
        Err(error)
    })();
    fs::remove_dir_all(stage)?;
    result
}

fn run() -> io::Result<()> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [cmd] = args.as_slice() else {
        return Err(invalid("usage: nixith-update verify|activate"));
    };
    if !matches!(cmd.as_str(), "verify" | "activate") && !(cfg!(trial_vm) && cmd == "prepare-trial")
    {
        return Err(invalid("usage: nixith-update verify|activate"));
    }
    if !fs::read_to_string("/proc/cmdline")?
        .split_whitespace()
        .any(|a| a == "nixith.update-test=1")
        || fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != "NixithOfflineUpdate"
        || !fs::read_to_string("/proc/sys/kernel/osrelease")?.starts_with("7.4.")
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
    {
        return Err(invalid("requires the disposable NixithOS Linux 7.4 guest"));
    }
    let images = verify()?;
    println!("NIXITH-UPDATE-VERIFIED");
    #[cfg(trial_vm)]
    if cmd == "prepare-trial" {
        return trial::publish(&images);
    }
    if cmd == "activate" {
        activate(images)?;
    }
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("nixith-update: {e}");
            ExitCode::FAILURE
        }
    }
}
