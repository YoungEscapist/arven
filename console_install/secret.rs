//! Interactive console passwords for Linux x86_64.

use std::ffi::{c_char, c_int, c_uint, c_ulonglong, c_void, CStr, CString};
use std::io::{self, Write};
use std::mem::MaybeUninit;

const MIN_PASSWORD: usize = 10;
const MAX_PASSWORD: usize = 128;
// Linux's canonical tty input buffer holds up to 4095 bytes plus the newline.
const LINE_CAPACITY: usize = 4096;
const STDIN: c_int = 0;
const TCSANOW: c_int = 0;
const TCSAFLUSH: c_int = 2;
const ISIG: c_uint = 0o000001;
const ICANON: c_uint = 0o000002;
const ECHO: c_uint = 0o000010;
const ECHONL: c_uint = 0o000100;

// The Linux x86_64 libc termios layout, including the speed fields.
#[repr(C)]
struct Termios {
    input: c_uint,
    output: c_uint,
    control: c_uint,
    local: c_uint,
    line: u8,
    chars: [u8; 32],
    input_speed: c_uint,
    output_speed: c_uint,
}

extern "C" {
    fn tcgetattr(fd: c_int, settings: *mut Termios) -> c_int;
    fn tcsetattr(fd: c_int, action: c_int, settings: *const Termios) -> c_int;
    fn read(fd: c_int, buffer: *mut c_void, length: usize) -> isize;
}

#[link(name = "sodium")]
extern "C" {
    fn sodium_init() -> c_int;
    fn sodium_memcmp(left: *const c_void, right: *const c_void, length: usize) -> c_int;
    fn sodium_memzero(buffer: *mut c_void, length: usize);
    fn crypto_pwhash_strbytes() -> usize;
    fn crypto_pwhash_opslimit_interactive() -> usize;
    fn crypto_pwhash_memlimit_interactive() -> usize;
    fn crypto_pwhash_str(
        output: *mut c_char,
        password: *const c_char,
        length: c_ulonglong,
        ops: c_ulonglong,
        memory: usize,
    ) -> c_int;
    fn crypto_pwhash_str_verify(
        encoded: *const c_char,
        password: *const c_char,
        length: c_ulonglong,
    ) -> c_int;
}

struct HiddenInput(Option<Termios>);

impl HiddenInput {
    fn start() -> io::Result<Self> {
        let mut settings = MaybeUninit::uninit();
        if unsafe { tcgetattr(STDIN, settings.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        let mut settings = unsafe { settings.assume_init() };
        let original_flags = settings.local;
        if original_flags & ICANON == 0 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "stdin must be a canonical tty",
            ));
        }
        // Keep terminal editing and EOF. Signal keys become input bytes.
        settings.local &= !(ECHO | ECHONL | ISIG);
        let result = set_terminal(TCSAFLUSH, &settings);
        settings.local = original_flags;
        let guard = Self(Some(settings));
        result?;
        Ok(guard)
    }

    fn restore(&mut self) -> io::Result<()> {
        if let Some(settings) = &self.0 {
            set_terminal(TCSANOW, settings)?;
            self.0 = None;
        }
        Ok(())
    }
}

impl Drop for HiddenInput {
    fn drop(&mut self) {
        let _ = self.restore();
    }
}

fn set_terminal(action: c_int, settings: &Termios) -> io::Result<()> {
    loop {
        if unsafe { tcsetattr(STDIN, action, settings) } == 0 {
            return Ok(());
        }
        let error = io::Error::last_os_error();
        if error.kind() != io::ErrorKind::Interrupted {
            return Err(error);
        }
    }
}

pub(super) struct Password {
    bytes: Box<[u8; LINE_CAPACITY]>,
    length: usize,
}

impl Password {
    fn read(prompt: &str, allow_menu: bool) -> Result<Option<Self>, String> {
        let _stdin = io::stdin().lock();
        let mut terminal = HiddenInput::start().map_err(|error| error.to_string())?;
        let mut stderr = io::stderr().lock();
        write!(stderr, "{prompt}")
            .and_then(|()| stderr.flush())
            .map_err(|error| error.to_string())?;

        let mut password = Self {
            bytes: Box::new([0; LINE_CAPACITY]),
            length: 0,
        };
        let count = unsafe { read(STDIN, password.bytes.as_mut_ptr().cast(), LINE_CAPACITY) };
        let read_result = if count < 0 {
            Err(io::Error::last_os_error().to_string())
        } else {
            Ok(count as usize)
        };

        terminal.restore().map_err(|error| error.to_string())?;
        writeln!(stderr).map_err(|error| error.to_string())?;

        let line = &password.bytes[..read_result?];
        let value = line
            .strip_suffix(b"\n")
            .ok_or("Password input ended before Enter.")?;
        if allow_menu && value.is_empty() {
            return Ok(None);
        }
        validate_password(value)?;
        password.length = value.len();
        Ok(Some(password))
    }

    fn as_ptr(&self) -> *const c_char {
        self.bytes.as_ptr().cast()
    }

    fn matches(&self, other: &Self) -> bool {
        self.length == other.length
            && unsafe {
                sodium_memcmp(self.as_ptr().cast(), other.as_ptr().cast(), self.length) == 0
            }
    }
}

impl Drop for Password {
    fn drop(&mut self) {
        unsafe { sodium_memzero(self.bytes.as_mut_ptr().cast(), LINE_CAPACITY) };
    }
}

fn validate_password(bytes: &[u8]) -> Result<(), String> {
    if !(MIN_PASSWORD..=MAX_PASSWORD).contains(&bytes.len()) {
        return Err("Password must contain 10 to 128 bytes.".into());
    }
    let text = std::str::from_utf8(bytes).map_err(|_| "Password must be valid UTF-8.")?;
    if text.chars().any(char::is_control) {
        return Err("Password must not contain control characters.".into());
    }
    Ok(())
}

struct Interactive {
    ops: c_ulonglong,
    memory: usize,
    string_bytes: usize,
}

impl Interactive {
    fn get() -> Result<Self, String> {
        if unsafe { sodium_init() } < 0 {
            return Err("Could not initialize password hashing.".into());
        }
        Ok(Self {
            ops: unsafe { crypto_pwhash_opslimit_interactive() } as c_ulonglong,
            memory: unsafe { crypto_pwhash_memlimit_interactive() },
            string_bytes: unsafe { crypto_pwhash_strbytes() },
        })
    }

    fn encoded(&self, encoded: &str) -> Result<CString, String> {
        let invalid = "Invalid password hash.".to_owned();
        if encoded.len() >= self.string_bytes {
            return Err(invalid);
        }
        // Fix the algorithm, version, memory, iterations and parallelism before
        // passing the hash to libsodium, which would otherwise use its costs.
        let prefix = format!(
            "$argon2id$v=19$m={},t={},p=1$",
            self.memory / 1024,
            self.ops
        );
        let (salt, hash) = encoded
            .strip_prefix(&prefix)
            .and_then(|body| body.split_once('$'))
            .ok_or_else(|| invalid.clone())?;
        if !base64_field(salt, 22) || !base64_field(hash, 43) {
            return Err(invalid);
        }
        CString::new(encoded).map_err(|_| invalid)
    }

    fn hash(&self, password: &Password) -> Result<String, String> {
        let mut output = vec![0u8; self.string_bytes];
        let status = unsafe {
            crypto_pwhash_str(
                output.as_mut_ptr().cast(),
                password.as_ptr(),
                password.length as c_ulonglong,
                self.ops,
                self.memory,
            )
        };
        if status != 0 {
            return Err("Could not hash the password.".into());
        }
        let encoded = CStr::from_bytes_until_nul(&output)
            .ok()
            .and_then(|hash| hash.to_str().ok())
            .ok_or("Invalid password hash.")?;
        self.encoded(encoded)?;
        Ok(encoded.to_owned())
    }

    fn verify(&self, encoded: &CStr, password: &Password) -> Result<(), String> {
        let status = unsafe {
            crypto_pwhash_str_verify(
                encoded.as_ptr(),
                password.as_ptr(),
                password.length as c_ulonglong,
            )
        };
        if status != 0 {
            return Err("Incorrect password.".into());
        }
        Ok(())
    }
}

fn base64_field(field: &str, length: usize) -> bool {
    field.len() == length
        && field
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'+' | b'/'))
}

pub fn setup() -> Result<String, String> {
    let params = Interactive::get()?;
    let password = Password::read("New password: ", false)?.ok_or("Missing password.")?;
    let confirmation =
        Password::read("Confirm password: ", false)?.ok_or("Missing confirmation.")?;
    if !password.matches(&confirmation) {
        return Err("Passwords do not match.".into());
    }
    params.hash(&password)
}

#[cfg(workstation)]
impl Password {
    pub(super) fn write_to(&self, mut pipe: impl Write) -> io::Result<()> {
        pipe.write_all(&self.bytes[..self.length])
    }

    fn check_disk(&self) -> Result<(), String> {
        if self.length < 16
            || !self.bytes[..self.length]
                .iter()
                .all(|b| (32..=126).contains(b))
        {
            return Err("Use a disk passphrase of 16 to 128 printable ASCII characters.".into());
        }
        Ok(())
    }
}

#[cfg(workstation)]
pub(super) fn enroll_disk(login: &str) -> Result<Password, String> {
    let params = Interactive::get()?;
    let encoded = params.encoded(login)?;
    let pass = Password::read("New disk passphrase: ", false)?.ok_or("Missing passphrase.")?;
    pass.check_disk()?;
    if params.verify(&encoded, &pass).is_ok() {
        return Err("Use different credentials for disk unlock and login.".into());
    }
    let confirm =
        Password::read("Repeat disk passphrase: ", false)?.ok_or("Missing confirmation.")?;
    if !pass.matches(&confirm) {
        return Err("Disk passphrases do not match.".into());
    }
    Ok(pass)
}

#[cfg(workstation)]
pub(super) fn unlock_disk() -> Result<Option<Password>, String> {
    let _ = Interactive::get()?;
    let pass = Password::read("Disk passphrase (Enter to power off): ", true)?;
    if let Some(value) = &pass {
        value.check_disk()?;
    }
    Ok(pass)
}

pub enum Login {
    Authenticated,
    Menu,
}

pub fn authenticate(encoded: &str, menu: bool) -> Result<Login, String> {
    let params = Interactive::get()?;
    let encoded = params.encoded(encoded)?;
    let Some(password) = Password::read(
        if menu {
            "Password: "
        } else {
            "Current password: "
        },
        menu,
    )?
    else {
        return Ok(Login::Menu);
    };
    params.verify(&encoded, &password)?;
    Ok(Login::Authenticated)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn password(value: &[u8]) -> Password {
        let mut bytes = Box::new([0; LINE_CAPACITY]);
        bytes[..value.len()].copy_from_slice(value);
        Password {
            bytes,
            length: value.len(),
        }
    }

    #[cfg(workstation)]
    #[test]
    fn disk_uses_printable_ascii_and_exact_bytes_without_a_line_ending() {
        assert!(password(&[b'x'; 15]).check_disk().is_err());
        assert!(password(&[b' '; 16]).check_disk().is_ok());
        assert!(password(&[0x80; 16]).check_disk().is_err());
        let exact = password(b"synthetic test passphrase ");
        let mut written = vec![];
        exact.write_to(&mut written).unwrap();
        assert_eq!(written, b"synthetic test passphrase ");
    }

    #[test]
    fn checks_password_byte_lengths_and_controls() {
        assert!(validate_password(&[b'a'; 9]).is_err());
        assert!(validate_password(&[b'a'; 10]).is_ok());
        assert!(validate_password(&[b'a'; 128]).is_ok());
        assert!(validate_password(&[b'a'; 129]).is_err());
        assert!(validate_password("пароль".as_bytes()).is_ok());
        for value in [
            "abcdefghi\0",
            "abcdefghi\t",
            "abcdefghi\u{7f}",
            "abcdefghi\u{85}",
        ] {
            assert!(validate_password(value.as_bytes()).is_err());
        }
    }

    #[test]
    fn matches_confirmation() {
        assert!(password(b"test-secret").matches(&password(b"test-secret")));
        assert!(!password(b"test-secret").matches(&password(b"test-secreT")));
        assert!(!password(b"test-secret").matches(&password(b"test-secrets")));
    }

    #[test]
    fn blocks_different_costs_and_malformed_records() {
        let params = Interactive::get().unwrap();
        let hash = format!(
            "$argon2id$v=19$m={},t={},p=1${}${}",
            params.memory / 1024,
            params.ops,
            "A".repeat(22),
            "A".repeat(43),
        );
        assert!(params.encoded(&hash).is_ok());
        for (original, modified) in [
            ("argon2id", "argon2i"),
            ("v=19", "v=16"),
            ("m=", "m=999999"),
            ("t=", "t=999999"),
            ("p=1", "p=2"),
            ("AA", "A="),
        ] {
            assert!(params
                .encoded(&hash.replacen(original, modified, 1))
                .is_err());
        }
        assert!(params.encoded(&(hash.clone() + "\n")).is_err());
        assert!(params.encoded(&(hash + "\0")).is_err());
    }

    #[test]
    fn round_trips_with_libsodium() {
        let params = Interactive::get().unwrap();
        let password = password(b"synthetic test password");
        let text = params.hash(&password).unwrap();
        assert!(text.is_ascii());
        let hash = params.encoded(&text).unwrap();
        assert!(params.verify(&hash, &password).is_ok());
        let mut password = password;
        password.bytes[0] = b'S';
        assert!(params.verify(&hash, &password).is_err());
    }
}
