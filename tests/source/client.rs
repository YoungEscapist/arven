//! Compile-time adapter for the fixed, diskless source profile test.
use super::{command, PACKAGES};
use std::fs;
use std::io;
use std::path::Path;

#[cfg(target_arch = "aarch64")]
const TARGET: &str = "aarch64-linux";
#[cfg(target_arch = "x86_64")]
const TARGET: &str = "x86_64-linux";

fn machine() -> bool {
    #[cfg(target_arch = "x86_64")]
    return fs::read_to_string("/sys/class/dmi/id/product_name")
        .is_ok_and(|s| s.trim() == "NixithSourceLab1");
    #[cfg(target_arch = "aarch64")]
    return fs::read("/sys/firmware/devicetree/base/compatible")
        .is_ok_and(|s| s.split(|&v| v == 0).any(|p| p == b"linux,dummy-virt"));
}

pub(super) fn managed() -> bool {
    Path::new("/etc/nit/managed").is_file()
        && fs::read_to_string("/etc/nixith/platform").is_ok_and(|s| s.trim() == TARGET)
        && fs::read_to_string("/proc/cmdline")
            .is_ok_and(|s| s.split_whitespace().any(|w| w == "nixith.source-test=1"))
        && machine()
}

pub(super) fn nit(args: &[&str]) -> io::Result<String> {
    match args {
        ["list", "--lock", _] => return command("/bin/nit", args),
        ["plan" | "select" | "switch", _] | ["verify"] => {}
        _ => return Err(io::Error::other("unknown source profile operation")),
    }
    let mut request = vec![
        "source-profile",
        "--root",
        PACKAGES,
        "--index",
        "/etc/nit/index.tsv",
        "--index-key",
        "/etc/nit/index.pub",
        "--index-signature",
        "/etc/nit/index.sig",
        "--recipe",
        "/etc/nit/recipe.tsv",
        "--recipe-key",
        "/etc/nit/recipe.pub",
        "--recipe-signature",
        "/etc/nit/recipe.sig",
        "--build-system",
        TARGET,
        "--system",
        TARGET,
        "--package",
        "xxd-include",
        "--inputs",
        "/input",
    ];
    if Path::new("/etc/nit/mixed").try_exists()? {
        if fs::read("/etc/nit/mixed")? != b"hello\n" {
            return Err(io::Error::other("unexpected binary selection"));
        }
        request.extend_from_slice(&["--binary", "hello", "--cache", "/input/cache"]);
    }
    request.push("--");
    request.extend_from_slice(args);
    command("/bin/nit", &request)
}
