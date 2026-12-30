//! Fixed diagnostic for the offline test machine only. Only the paired
//! benchmark build also accepts the separate, guarded sudo-rs session.
use std::env;
use std::fs;
use std::io::{self, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::Path;

fn main() -> io::Result<()> {
    // The interruption fixture counts all entries, including failures.
    // Keep serial diagnostics out of the timed path and interactive menu.
    #[cfg(not(any(bench_action, access_menu)))]
    eprintln!("NX-IDENTITY-ENTERED");
    let status = fs::read_to_string("/proc/self/status")?;
    let fields = |key: &str| {
        status
            .lines()
            .find(|line| line.starts_with(key))
            .unwrap_or("")
            .split_whitespace()
            .skip(1)
            .collect::<Vec<_>>()
    };
    let private = fs::symlink_metadata("/run/nx-action")?;
    let private_net = fs::read_link("/proc/self/ns/net")? != fs::read_link("/proc/1/ns/net")?;
    let through_ninit = fields("PPid:") == ["1"]
        && fields("NoNewPrivs:") == ["1"]
        && env::vars_os().count() == 2
        && env::var("LC_ALL").as_deref() == Ok("C")
        && private_net;
    #[cfg(bench_action)]
    let through_sudo = fields("PPid:")
        .as_slice()
        .first()
        .and_then(|v| v.parse::<u32>().ok())
        .is_some_and(|p| p > 1)
        && env::var("SUDO_UID").as_deref() == Ok("1000")
        && env::var("SUDO_USER").as_deref() == Ok("demo")
        && fields("NoNewPrivs:") == ["0"]
        && !private_net;
    #[cfg(not(bench_action))]
    let through_sudo = false;
    #[cfg(bench_action)]
    if !Path::new("/run/nx-timed-action").is_file()
        || Path::new("/bin/sudo").try_exists()? != through_sudo
        || Path::new("/bin/verdict-probe").try_exists()? != through_ninit
        || Path::new("/dev/vda").try_exists()?
        || Path::new("/etc/shadow").try_exists()?
    {
        return Err(io::Error::other("unexpected benchmark machine"));
    }
    if env::args_os().ne(["/libexec/nixith/identity", "--uid"])
        || !Path::new("/run/nx-auth-test").is_file()
        || fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != "NixithAccessLab1"
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || !fs::read_to_string("/proc/cmdline")?
            .split_whitespace()
            .any(|w| w == "nixith.access-test=1")
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || !(through_ninit || through_sudo)
        || fields("Uid:") != ["0"; 4]
        || fields("Gid:") != ["0"; 4]
        || env::var_os("NX_FOREIGN").is_some()
        || env::var("PATH").as_deref() != Ok("/bin")
        || !matches!(fs::symlink_metadata("/proc/self/fd/9"), Err(e) if e.kind() == io::ErrorKind::NotFound)
        || !private.is_dir()
        || private.mode() & 0o7777 != 0o700
        || private.uid() != 0
        || private.gid() != 0
    {
        return Err(io::Error::other("unexpected diagnostic context"));
    }
    // The benchmark requires exactly one line per request and no line on
    // the empty retry. Both providers use the same private tmpfs directory.
    #[cfg(bench_action)]
    writeln!(
        fs::OpenOptions::new()
            .create(true)
            .append(true)
            .mode(0o600)
            .open("/run/nx-action/entered")?,
        "{}",
        std::process::id()
    )?;
    // Root-only negative control: a successful exit without any report.
    #[cfg(not(any(bench_action, access_menu)))]
    if Path::new("/run/nx-action/omit").try_exists()? {
        eprintln!("NX-IDENTITY-OMIT");
        return Ok(());
    }
    let mut result = fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open("/run/nx-action/result")?;
    let origin = if through_ninit {
        "ppid=1 nnp=1 net=private"
    } else {
        "origin=1000"
    };
    writeln!(
        result,
        "uid=0 gid=0 {origin} path=/bin fd9=closed pid={}",
        std::process::id()
    )?;
    // In the RAM interruption test only, let ninit observe a oneshot that
    // has produced its report but has not yet finished starting.
    #[cfg(not(any(bench_action, access_menu)))]
    let delay = Path::new("/run/nx-action/hold-start");
    #[cfg(not(any(bench_action, access_menu)))]
    if delay.try_exists()? {
        eprintln!("NX-IDENTITY-HELD");
        for _ in 0..350 {
            if !delay.try_exists()? {
                return Ok(());
            }
            std::thread::sleep(std::time::Duration::from_millis(10));
        }
        return Err(io::ErrorKind::TimedOut.into());
    }
    Ok(())
}
