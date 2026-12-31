//! This fixture is linked into a PAM test module and a separate console test program.
//! Both use the same Rust Password type and libsodium settings as the installer.
extern crate nith_access;
#[path = "../../access/input.rs"]
mod input;
#[allow(dead_code)]
#[path = "../../console_install/raw_mode.rs"]
mod raw_mode;
mod record;
#[allow(dead_code)]
#[path = "../../console_install/secret.rs"]
mod secret;

use secret::Password;
use std::fs;
use std::path::Path;

use record::{version, Version, STORE};

unsafe extern "C" {
    fn getuid() -> u32;
    fn geteuid() -> u32;
}

mod layout;
use layout::expected_action;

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
        && record::private_directory()
}

fn account() -> Option<()> {
    if !guest() || !record::unlocked() {
        return None;
    }
    let passwd = input::read("/etc/passwd", true).ok()?;
    let names = nith_access::accounts(&passwd).ok()?;
    (names.get("demo") == Some(&1000)).then_some(())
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

    fn save(encoded: String, replacement: Option<&Password>) -> Option<bool> {
        #[cfg(doas_action)]
        let _commit = record::write_lock().ok()?;
        account()?;
        let replace = replacement.is_some();
        let path = if replace {
            "/state/password.next"
        } else {
            STORE
        };
        let old = if replace { Some(version()?) } else { None };
        let created = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(path);
        let encoded = match created {
            Ok(mut file) => {
                file.write_all(encoded.as_bytes()).ok()?;
                file.sync_all().ok()?;
                encoded
            }
            // Only a new explicit submission of the same password can
            // complete an interrupted replacement. No password in argv.
            #[cfg(doas_action)]
            Err(error) if replace && error.kind() == std::io::ErrorKind::AlreadyExists => {
                let staged = record::stamp(path)?;
                let saved = String::from_utf8(input::read(path, true).ok()?).ok()?;
                secret::check_local(&saved, replacement?).ok()?;
                if record::stamp(path)? != staged {
                    return None;
                }
                input::open_input(path).ok()?.sync_all().ok()?;
                saved
            }
            Err(_) => return None,
        };
        let state = fs::File::open("/state").ok()?;
        if replace {
            let staged = record::stamp(path)?;
            state.sync_all().ok()?;
            #[cfg(doas_action)]
            record::checkpoint("password-staged").ok()?;
            account()?;
            if version() != old
                || record::stamp(path)? != staged
                || input::read(path, true).ok()? != encoded.as_bytes()
            {
                return None;
            }
            fs::rename(path, STORE).ok()?;
            #[cfg(doas_action)]
            record::checkpoint("password-renamed").ok()?;
        }
        state.sync_all().ok()?;
        version()?;
        Some(fs::read_to_string(STORE).ok()? == encoded)
    }

    fn select(action: &str) -> Option<bool> {
        if !guest() {
            return None;
        }
        match action {
            "setup" => {
                let saved = save(secret::setup().ok()?, None)?;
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
                    save(pass.hash().ok()?, Some(&pass))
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
