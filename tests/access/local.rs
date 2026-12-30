//! This fixture is linked into a PAM test module and a separate console test program.
//! Both use the same Rust Password type and libsodium settings as the installer.
#[path = "../../access/input.rs"]
mod input;
#[allow(dead_code)]
#[path = "../../console_install/raw_mode.rs"]
mod raw_mode;
#[allow(dead_code)]
#[path = "../../console_install/secret.rs"]
mod secret;

use secret::Password;
use std::fs;
use std::os::unix::fs::MetadataExt;
use std::path::Path;

const STORE: &str = "/state/password";

unsafe extern "C" {
    fn getuid() -> u32;
    fn geteuid() -> u32;
}

fn expected_action() -> bool {
    let path = Path::new("/libexec/nixith/identity");
    if cfg!(all(validate_sudo, console_sudo_session)) {
        path.symlink_metadata().is_ok_and(|s| {
            s.is_file()
                && s.uid() == 0
                && s.gid() == 0
                && s.nlink() == 1
                && s.mode() & 0o7777 == 0o755
        })
    } else {
        matches!(path.try_exists(), Ok(false))
    }
}

fn guest() -> bool {
    // SAFETY: Linux getuid and geteuid have no preconditions.
    let ids = unsafe { (getuid(), geteuid()) };
    let equals = |p, value| fs::read_to_string(p).is_ok_and(|s| s.trim() == value);
    let caller = if cfg!(all(validate_sudo, pam_module)) {
        (1000, 0)
    } else {
        (0, 0)
    };
    ids == caller
        && Path::new("/run/nx-auth-test").is_file()
        && equals("/sys/class/dmi/id/product_name", "NixithAccessLab1")
        && equals("/proc/sys/kernel/osrelease", "7.4.0")
        && equals("/proc/1/comm", "ninit")
        && fs::read_to_string("/proc/cmdline")
            .is_ok_and(|s| s.split_whitespace().any(|w| w == "nixith.access-test=1"))
        && matches!(Path::new("/bin/sudo").try_exists(), Ok(present) if present == cfg!(validate_sudo))
        && expected_action()
        && ["/etc/shadow", "/libexec/nixith/unix_chkpwd"]
            .iter()
            .all(|p| matches!(Path::new(p).try_exists(), Ok(false)))
        && fs::symlink_metadata("/state")
            .is_ok_and(|s| s.is_dir() && s.uid() == 0 && s.gid() == 0 && s.mode() & 0o7777 == 0o700)
}

fn account() -> Option<()> {
    if !guest() || Path::new("/run/nx-account-locked").try_exists().ok()? {
        return None;
    }
    let passwd = input::read("/etc/passwd", true).ok()?;
    let names = nith_access::accounts(&passwd).ok()?;
    (names.get("demo") == Some(&1000)).then_some(())
}

#[derive(Eq, PartialEq)]
struct Version(u64, u64, i64, i64);

fn version() -> Option<Version> {
    let m = fs::symlink_metadata(STORE).ok()?;
    (m.is_file()
        && m.uid() == 0
        && m.gid() == 0
        && m.nlink() == 1
        && m.mode() & 0o7777 == 0o600
        && (1..=256).contains(&m.len()))
    .then_some(Version(m.dev(), m.ino(), m.ctime(), m.ctime_nsec()))
}

fn verify(check: impl FnOnce(&str) -> bool) -> Option<Version> {
    account()?;
    let prior = version()?;
    let stored = input::read(STORE, true).ok()?;
    let encoded = std::str::from_utf8(&stored).ok()?;
    check(encoded).then_some(())?;
    account()?;
    (version()? == prior).then_some(prior)
}

fn check(pass: &Password) -> Option<Version> {
    verify(|encoded| secret::check_local(encoded, pass).is_ok())
}

#[cfg(pam_module)]
mod bridge {
    use super::*;
    use std::ffi::c_void;

    // The PAM token is borrowed for this call only. The handle gets only a
    // file version so account management can detect changes since authentication.
    #[no_mangle]
    pub unsafe extern "C" fn nx_match(ptr: *const u8, len: usize) -> *mut c_void {
        if ptr.is_null() || !(10..=128).contains(&len) {
            return std::ptr::null_mut();
        }
        let mut pass = Password::empty();
        // SAFETY: the C adapter supplies exactly len readable bytes from PAM.
        for &b in unsafe { std::slice::from_raw_parts(ptr, len) } {
            pass.push(b);
        }
        match check(&pass) {
            Some(data) => Box::into_raw(Box::new(data)).cast(),
            None => std::ptr::null_mut(),
        }
    }

    #[no_mangle]
    pub unsafe extern "C" fn nx_current(ptr: *const c_void) -> i32 {
        if ptr.is_null() || account().is_none() {
            return 0;
        }
        // SAFETY: this is our own private data, owned by the active PAM handle.
        let prior = unsafe { &*ptr.cast::<Version>() };
        i32::from(version().as_ref() == Some(prior))
    }

    #[cfg(console_sudo_session)]
    #[no_mangle]
    pub unsafe extern "C" fn nx_session_status(ptr: *const c_void) -> i32 {
        if ptr.is_null() || account().is_none() {
            return 0;
        }
        let Some(now) = version() else {
            return 0;
        };
        // SAFETY: this is the version that nx_match registered on this PAM handle.
        let prior = unsafe { &*ptr.cast::<Version>() };
        if &now == prior {
            1
        } else {
            -1
        }
    }

    #[no_mangle]
    pub unsafe extern "C" fn nx_forget(ptr: *mut c_void) {
        if !ptr.is_null() {
            // SAFETY: called once by pam_end or after a failed pam_set_data.
            drop(unsafe { Box::from_raw(ptr.cast::<Version>()) });
        }
    }
}

#[cfg(not(pam_module))]
fn main() -> std::process::ExitCode {
    use std::io::{Read, Write};
    use std::os::unix::fs::OpenOptionsExt;
    use std::process::ExitCode;

    fn save(encoded: &str, replace: bool) -> Option<bool> {
        account()?;
        let path = if replace {
            "/state/password.next"
        } else {
            STORE
        };
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(path)
            .ok()?;
        file.write_all(encoded.as_bytes()).ok()?;
        file.sync_all().ok()?;
        if replace {
            version()?;
            fs::rename(path, STORE).ok()?;
        }
        fs::File::open("/state").ok()?.sync_all().ok()?;
        version()?;
        Some(fs::read_to_string(STORE).ok()? == encoded)
    }

    fn select(action: &str) -> Option<bool> {
        if !guest() {
            return None;
        }
        match action {
            "setup" => {
                let saved = save(&secret::setup().ok()?, false)?;
                if saved {
                    println!("NX-LOGIN saved");
                }
                return Some(saved);
            }
            "login" => {
                let ok = verify(|encoded| {
                    matches!(
                        secret::authenticate(encoded, true),
                        Ok(secret::Login::Authenticated)
                    )
                })
                .is_some();
                println!("NX-LOGIN {}", if ok { "accepted" } else { "refused" });
                return Some(ok);
            }
            "verify" | "replace" => (),
            _ => return None,
        }
        let mut pass = Password::empty();
        // The unbuffered pipe carries exactly one synthetic answer and EOF.
        use std::os::fd::AsFd;
        let mut pipe = fs::File::from(std::io::stdin().as_fd().try_clone_to_owned().ok()?);
        let mut byte = [0];
        for i in 0..=128 {
            pipe.read_exact(&mut byte).ok()?;
            if byte[0] == b'\n' {
                if pipe.read(&mut byte).ok()? != 0 {
                    return None;
                }
                return if action == "verify" {
                    Some(check(&pass).is_some())
                } else {
                    save(&pass.hash().ok()?, true)
                };
            }
            if i == 128 {
                return None;
            }
            pass.push(byte[0]);
        }
        None
    }

    let result = match std::env::args().skip(1).collect::<Vec<_>>().as_slice() {
        [op] => select(op),
        _ => None,
    };
    match result {
        Some(true) => ExitCode::SUCCESS,
        Some(false) => ExitCode::from(1),
        None => ExitCode::from(2),
    }
}
