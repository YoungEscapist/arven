//! Nonprivileged clock. The default build allows validation only.
//! A separate benchmark build requires the fixed lab diagnostic.
use std::fs;
use std::io;
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::Instant;

mod layout;

fn refusal() -> io::Error {
    io::Error::other("unexpected authentication timing state")
}

fn main() -> io::Result<()> {
    let caller = fs::metadata("/proc/self")?;
    let sudo = Path::new("/bin/sudo").try_exists()?;
    if std::env::args_os().count() != 1
        || caller.uid() != 1000
        || caller.gid() != 1000
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != "NixithAccessLab1"
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || !fs::read_to_string("/proc/cmdline")?
            .split_whitespace()
            .any(|w| w == "nixith.access-test=1")
        || !layout::expected_action()
        || Path::new("/run/nx-timed-action").try_exists()? != cfg!(bench_action)
        || Path::new("/bin/verdict-probe").try_exists()? == sudo
        || Path::new("/etc/shadow").try_exists()?
        || Path::new("/dev/vda").try_exists()?
        || !fs::read_to_string("/proc/self/status")?.lines().any(|l| {
            l.split_whitespace().collect::<Vec<_>>()
                == ["NoNewPrivs:", if sudo { "0" } else { "1" }]
        })
    {
        return Err(refusal());
    }
    let mut client = if sudo {
        let mut cmd = Command::new("/bin/sudo");
        cmd.args(["-S", "-p", ""]);
        #[cfg(not(bench_action))]
        cmd.arg("-v");
        #[cfg(bench_action)]
        cmd.args(["--", layout::ACTION, "--uid"]);
        cmd
    } else {
        let mut cmd = Command::new("/bin/verdict-probe");
        cmd.args(["ask", "exact"]);
        cmd
    };
    client
        .env_clear()
        .env("PATH", "/bin")
        .env("LC_ALL", "C")
        .stdin(Stdio::inherit())
        .stderr(Stdio::inherit())
        .stdout(Stdio::piped());
    let start = Instant::now();
    let result = client.output()?;
    let elapsed = start.elapsed().as_nanos();
    if !result.status.success()
        || result.stdout
            != if sudo {
                &b""[..]
            } else if cfg!(bench_action) {
                &b"uid=1000 unit-ran\n"[..]
            } else {
                &b"uid=1000 verified-only\n"[..]
            }
        || fs::metadata("/proc/self")?.uid() != 1000
    {
        return Err(refusal());
    }
    println!("{elapsed}");
    Ok(())
}
