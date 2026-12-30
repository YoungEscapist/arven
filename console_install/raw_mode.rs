//! Terminal settings shared by the installer, its disk-free tour and login.
use std::ffi::{c_int, c_uint};
use std::io;
use std::mem::MaybeUninit;

const STDIN: c_int = 0;
const TCSANOW: c_int = 0;
const TCSAFLUSH: c_int = 2;
const ISIG: c_uint = 0o000001;
const ICANON: c_uint = 0o000002;
const ECHO: c_uint = 0o000010;
const ECHONL: c_uint = 0o000100;

// The Linux x86_64 libc termios layout, including the speed fields.
#[repr(C)]
#[derive(Clone, Copy)]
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
}

/// Keep canonical editing during login. The installer reads individual keys.
/// In both cases the terminal must never echo credentials.
pub(super) struct RawMode {
    original: Option<Termios>,
    restore_action: c_int,
}

impl RawMode {
    pub(super) fn start(single_keys: bool) -> io::Result<Self> {
        let mut settings = MaybeUninit::uninit();
        if unsafe { tcgetattr(STDIN, settings.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        let mut mode = unsafe { settings.assume_init() };
        if !single_keys && mode.local & ICANON == 0 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "stdin must be a canonical tty",
            ));
        }
        let original = Self {
            original: Some(mode),
            restore_action: if single_keys { TCSAFLUSH } else { TCSANOW },
        };
        mode.local &= !(ECHO | ECHONL | ISIG);
        if single_keys {
            mode.local &= !(ICANON | 0o100000); // IEXTEN
            mode.input &= !(0o2000 | 0o10000 | 0o400 | 0o200 | 0o100); // IXON, IXOFF, CR/LF translation
            mode.chars[5] = 0; // VTIME
            mode.chars[6] = 1; // VMIN
        }
        set_terminal(TCSAFLUSH, &mode)?;
        Ok(original)
    }

    pub(super) fn restore(&mut self) -> io::Result<()> {
        if let Some(settings) = &self.original {
            set_terminal(self.restore_action, settings)?;
            self.original = None;
        }
        Ok(())
    }
}

impl Drop for RawMode {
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
