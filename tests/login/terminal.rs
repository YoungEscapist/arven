//! UID 1000 client for the disposable verification guest. No PAM module,
//! credential file reader, policy engine or service entry point.
#![cfg(all(target_os = "linux", target_arch = "x86_64"))]
#[cfg(any(
    access_paired,
    access_service,
    access_pam_lab,
    doas_action,
    access_menu,
    nx_login_client,
    nx_login_module,
    not(access_console_lab)
))]
compile_error!("verification client only");
extern crate nith_access;
mod hidden;
#[path = "../../access/input.rs"]
mod input;
#[path = "../../console_install/raw_mode.rs"]
#[allow(dead_code)]
mod raw_mode;
#[path = "../../console_install/secret.rs"]
#[allow(dead_code)]
mod secret;
mod wire;

use std::io::{self, IsTerminal, Write};
use std::net::Shutdown;
use std::os::fd::AsRawFd;
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::process::ExitCode;
use std::time::Duration;
use wire::{arguments, context, invalid, listener_id, receive, CHANNEL, QUERIES};

unsafe extern "C" {
    fn nx_system_manager(fd: std::ffi::c_int) -> std::ffi::c_int;
}

fn client(args: &[String]) -> io::Result<ExitCode> {
    context(1000)?;
    for fd in [0, 1, 2] {
        if std::fs::read_link(format!("/proc/self/fd/{fd}"))? != Path::new("/dev/tty1") {
            return Err(invalid());
        }
    }
    if args.first().map(String::as_str) != Some("--")
        || !io::stdin().is_terminal()
        || !io::stderr().is_terminal()
        || !io::stdout().is_terminal()
    {
        return Err(invalid());
    }
    let id = (0..QUERIES.len() as u8)
        .find(|&index| arguments(index).as_deref() == Some(&args[1..]))
        .ok_or_else(invalid)?;
    let original = listener_id(false)?;
    let mut socket = UnixStream::connect(CHANNEL)?;
    // SAFETY: the listening endpoint must be the one held by PID 1.
    if listener_id(false)? != original || unsafe { nx_system_manager(socket.as_raw_fd()) } != 1 {
        return Err(invalid());
    }
    socket.set_write_timeout(Some(Duration::from_secs(2)))?;
    socket.write_all(&[b'N', b'X', b'V', b'1', id])?;
    let mut code = [0];
    receive(&mut socket, &mut code, Duration::from_secs(6), false)?;
    match code[0] {
        b'D' => {
            println!("Denied before PAM. No command ran.");
            return Ok(ExitCode::from(2));
        }
        b'?' => (),
        _ => return Err(invalid()),
    }
    let answer = hidden::answer(&mut socket, wire::ANSWER_LIMIT)?;
    socket.shutdown(Shutdown::Write)?;
    if !answer {
        println!("Cancelled. No command ran.");
        return Ok(ExitCode::from(3));
    }
    let mut result = [0; 2];
    if receive(&mut socket, &mut result, Duration::from_secs(20), true)? != 1 {
        return Err(invalid());
    }
    context(1000)?;
    let status = match result[0] {
        b'A' => {
            println!(
                "Verified only. PAM accepted. Rust + Rattle 544/544. UID 1000. No command ran."
            );
            ExitCode::SUCCESS
        }
        b'N' => {
            println!("Authentication refused. No command ran.");
            ExitCode::from(3)
        }
        b'B' => {
            println!("Account refused. No command ran.");
            ExitCode::from(3)
        }
        _ => return Err(invalid()),
    };
    Ok(status)
}

fn main() -> ExitCode {
    let Some(args) = std::env::args_os()
        .skip(1)
        .map(|s| s.into_string().ok())
        .collect::<Option<Vec<_>>>()
    else {
        return ExitCode::from(2);
    };
    client(&args).unwrap_or_else(|_| {
        eprintln!("Verification unavailable. No command ran.");
        ExitCode::from(2)
    })
}
