//! Test PAM providers share the installer parser. The session verifier also
//! requires the account and public settings published at login.
use super::{private, secret, Settings};
use std::ffi::c_void;
use std::fs;
use std::os::unix::fs::MetadataExt;
#[cfg(not(nx_session_verify))]
use std::path::Path;

#[cfg(all(not(nx_session_verify), not(nx_pair_test)))]
const PRODUCT: &str = "NixithLoginTest1";
#[cfg(all(nx_session_verify, not(nx_pair_test)))]
const PRODUCT: &str = "NixithVerifyTest1";
#[cfg(nx_pair_test)]
const PRODUCT: &str = "NixithPairTest01";

#[derive(Debug, PartialEq, Eq)]
struct Stamp(u64, u64, i64, i64, u64);

fn stamp(path: &str, limit: u64) -> Option<Stamp> {
    file_stamp(path, 0o600, limit)
}

fn file_stamp(path: &str, mode: u32, limit: u64) -> Option<Stamp> {
    let m = fs::symlink_metadata(path).ok()?;
    (m.is_file()
        && m.uid() == 0
        && m.gid() == 0
        && m.nlink() == 1
        && m.mode() & 0o7777 == mode
        && (1..=limit).contains(&m.len()))
    .then_some(Stamp(m.dev(), m.ino(), m.ctime(), m.ctime_nsec(), m.len()))
}

// No PAM handle data contains a password, token or encoded hash.
#[derive(Debug, PartialEq, Eq)]
struct Account {
    name: String,
    identity: Stamp,
    settings: Stamp,
    password: Stamp,
    #[cfg(nx_session_verify)]
    session: Session,
}

#[cfg(nx_session_verify)]
#[derive(Debug, PartialEq, Eq)]
struct Session {
    directory: Stamp,
    user: Stamp,
    passwd: Stamp,
}

#[cfg(nx_session_verify)]
fn session(installed: &Settings) -> Option<Session> {
    const DIRECTORY: &str = "/run/nixith-settings";
    const USER: &str = "/run/nixith-settings/user";
    const PASSWD: &str = "/etc/passwd";
    let dir = fs::symlink_metadata(DIRECTORY).ok()?;
    if !dir.is_dir()
        || dir.uid() != 0
        || dir.gid() != 0
        || dir.mode() & 0o7777 != 0o755
        || !matches!(
            fs::symlink_metadata("/state/password.next"),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound
        )
    {
        return None;
    }
    let user = file_stamp(USER, 0o644, 33)?;
    let passwd = file_stamp(PASSWD, 0o644, 4096)?;
    let name = &installed.user;
    if fs::read_to_string(USER).ok()? != format!("{name}\n") {
        return None;
    }

    // Settings::activate replaces the single demo record in this template.
    // Requiring the canonical result also rejects duplicate names and IDs.
    let display = if installed.display.is_empty() {
        name
    } else {
        &installed.display
    };
    let record = format!("{name}:x:1000:1000:{display}:/home/{name}:/bin/sh");
    let expected = include_str!("../../configs/console/etc/passwd")
        .replace("demo:x:1000:1000:Demo:/home/demo:/bin/sh", &record);
    if fs::read_to_string(PASSWD).ok()? != expected {
        return None;
    }
    Some(Session {
        directory: Stamp(
            dir.dev(),
            dir.ino(),
            dir.ctime(),
            dir.ctime_nsec(),
            dir.len(),
        ),
        user,
        passwd,
    })
}

fn account(name: &[u8]) -> Option<Account> {
    let dir = fs::symlink_metadata("/state").ok()?;
    if !dir.is_dir()
        || dir.uid() != 0
        || dir.gid() != 0
        || dir.mode() & 0o7777 != 0o700
        || fs::read_to_string("/proc/sys/kernel/osrelease")
            .ok()?
            .trim()
            != "7.4.0"
        || fs::read_to_string("/proc/1/comm").ok()?.trim() != "ninit"
        || fs::read_to_string("/sys/class/dmi/id/product_name")
            .ok()?
            .trim()
            != PRODUCT
        || fs::read_to_string("/etc/nixith/role").ok()? != "system\n"
        || fs::read_to_string("/etc/nixith/volume").ok()? != "NX-LUKS2-1\n"
    {
        return None;
    }
    #[cfg(not(nx_session_verify))]
    if Path::new("/run/nixith-settings").try_exists().ok()? {
        return None;
    }
    let identity = stamp("/state/identity", 256)?;
    let settings = stamp("/state/settings", 512)?;
    let password = stamp("/state/password", 256)?;
    let installed = Settings::load().ok()?;
    if installed.user.as_bytes() != name || !super::choices::valid_user(&installed.user) {
        return None;
    }
    Some(Account {
        #[cfg(nx_session_verify)]
        session: session(&installed)?,
        name: installed.user,
        identity,
        settings,
        password,
    })
}

fn verify(name: &[u8], token: &[u8]) -> Option<Account> {
    let prior = account(name)?;
    let mut password = secret::Password::empty();
    for &byte in token {
        password.push(byte);
    }
    secret::check_local(&private("/state/password").ok()?, &password).ok()?;
    drop(password);
    (account(name)? == prior).then_some(prior)
}

#[no_mangle]
pub unsafe extern "C" fn nx_login_match(
    user: *const u8,
    size: usize,
    token: *const u8,
    length: usize,
) -> *mut c_void {
    if user.is_null()
        || token.is_null()
        || !(1..=32).contains(&size)
        || !(10..=128).contains(&length)
    {
        return std::ptr::null_mut();
    }
    // SAFETY: Linux-PAM owns both C strings. The adapter supplies the byte
    // lengths of bounded, nonempty strings for this synchronous call only.
    let (name, value) = unsafe {
        (
            std::slice::from_raw_parts(user, size),
            std::slice::from_raw_parts(token, length),
        )
    };
    verify(name, value).map_or(std::ptr::null_mut(), |a| Box::into_raw(Box::new(a)).cast())
}

#[no_mangle]
pub unsafe extern "C" fn nx_login_current(
    data: *const c_void,
    user: *const u8,
    size: usize,
) -> i32 {
    if data.is_null() || user.is_null() || !(1..=32).contains(&size) {
        return 0;
    }
    // SAFETY: this module registered the account on the same live PAM handle.
    // The adapter bounds the borrowed name by its NUL terminator.
    let (saved, name) = unsafe {
        (
            &*data.cast::<Account>(),
            std::slice::from_raw_parts(user, size),
        )
    };
    i32::from(account(name).as_ref() == Some(saved))
}

#[no_mangle]
pub unsafe extern "C" fn nx_login_release(data: *mut c_void) {
    if !data.is_null() {
        // SAFETY: called once, by the adapter on registration failure or via
        // PAM's cleanup callback after a successful ownership transfer.
        drop(unsafe { Box::from_raw(data.cast::<Account>()) });
    }
}
