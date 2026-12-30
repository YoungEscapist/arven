//! Sole action of the in-memory sudo-rs fixture. Report scalar facts, then exit.
use std::env;
use std::fs;
use std::process::ExitCode;

fn main() -> ExitCode {
    // A denied invocation must not reach this program, even with invalid arguments.
    eprintln!("NX-IDENTITY-ENTERED");
    if env::args_os().skip(1).ne(["--uid"]) {
        return ExitCode::from(2);
    }
    let status = fs::read_to_string("/proc/self/status").unwrap();
    let ids = |field: &str| {
        let line = status.lines().find(|line| line.starts_with(field)).unwrap();
        line.split_whitespace()
            .skip(1)
            .collect::<Vec<_>>()
            .join(",")
    };
    if ids("Uid:") != "0,0,0,0"
        || ids("Gid:") != "0,0,0,0"
        || env::var_os("NX_FOREIGN").is_some()
        || env::var("PATH").as_deref() != Ok("/bin")
        || env::var("SUDO_UID").as_deref() != Ok("1000")
        || fs::read_link("/proc/self/fd/9").is_ok()
    {
        return ExitCode::from(1);
    }
    println!("uid=0 gid=0 origin=1000 path=/bin NX_FOREIGN=absent fd9=closed");
    ExitCode::SUCCESS
}
