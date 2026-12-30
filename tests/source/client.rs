//! Compile-time adapter for the fixed, diskless source profile test.
use super::{command, PACKAGES};
use std::fs;
use std::io;
use std::path::Path;

pub(super) fn managed() -> bool {
    Path::new("/etc/nit/managed").is_file()
        && fs::read_to_string("/proc/cmdline")
            .is_ok_and(|s| s.split_whitespace().any(|w| w == "nixith.source-test=1"))
        && fs::read_to_string("/sys/class/dmi/id/product_name")
            .is_ok_and(|s| s.trim() == "NixithSourceLab1")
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
        "x86_64-linux",
        "--system",
        "x86_64-linux",
        "--package",
        "xxd-include",
        "--inputs",
        "/input",
        "--",
    ];
    request.extend_from_slice(args);
    command("/bin/nit", &request)
}
