//! Fixed diagnostic run by ninit in the offline test machine only.
use std::env;
use std::fs;
use std::io::{self, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::Path;

fn main() -> io::Result<()> {
    // Count *entries*, even if a check below fails before writing a result.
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
    if env::args_os().ne(["/libexec/nixith/identity", "--uid"])
        || !Path::new("/run/nx-auth-test").is_file()
        || fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != "NixithAccessLab1"
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || !fs::read_to_string("/proc/cmdline")?
            .split_whitespace()
            .any(|w| w == "nixith.access-test=1")
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || fields("PPid:") != ["1"]
        || fields("Uid:") != ["0"; 4]
        || fields("Gid:") != ["0"; 4]
        || fields("NoNewPrivs:") != ["1"]
        || env::vars_os().count() != 2
        || env::var("PATH").as_deref() != Ok("/bin")
        || env::var("LC_ALL").as_deref() != Ok("C")
        || fs::read_link("/proc/self/ns/net")? == fs::read_link("/proc/1/ns/net")?
        || !matches!(fs::symlink_metadata("/proc/self/fd/9"), Err(e) if e.kind() == io::ErrorKind::NotFound)
        || !private.is_dir()
        || private.mode() & 0o7777 != 0o700
        || private.uid() != 0
        || private.gid() != 0
    {
        return Err(io::Error::other("unexpected diagnostic context"));
    }
    // Root-only negative control: a successful exit without any report.
    if Path::new("/run/nx-action/omit").try_exists()? {
        eprintln!("NX-IDENTITY-OMIT");
        return Ok(());
    }
    let mut result = fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open("/run/nx-action/result")?;
    writeln!(
        result,
        "uid=0 gid=0 ppid=1 nnp=1 net=private path=/bin fd9=closed pid={}",
        std::process::id()
    )?;
    // In the RAM interruption test only, let ninit observe a oneshot that
    // has produced its report but has not yet finished starting.
    let delay = Path::new("/run/nx-action/hold-start");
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
