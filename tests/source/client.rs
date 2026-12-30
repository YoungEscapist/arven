//! Compile-time adapter for the fixed, diskless source profile test.
use super::{bytes, command, context, nith, require, Draft, CATALOG, ENTRY, PACKAGES, ROOT};
use std::fs;
use std::io::{self, Write};
use std::path::Path;
use std::process::Command;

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

const SIGNED: &[&str] = &[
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
    "--inputs",
    "/input",
];

fn variants() -> io::Result<bool> {
    let path = Path::new("/etc/nit/variants");
    if !path.try_exists()? {
        return Ok(false);
    }
    require(
        bytes(path)? == b"xxd-render\n",
        "unexpected variant configuration",
    )?;
    Ok(true)
}

// Derive the selection from one snapshot. Neither a package name from the
// caller nor the output of the planner is ever interpolated into a path.
pub(super) fn prepare_options(path: &Path) -> io::Result<Draft> {
    require(
        bytes(Path::new("/etc/nit/mixed"))? == b"hello\n",
        "expected the signed mixed catalogue",
    )?;
    let draft = Draft::create(Path::new(ROOT))?;
    fs::write(draft.0.join("options.nith"), bytes(path)?)?;
    let choice = nith(&["source-options", &draft.path("options.nith")])?;
    let input = draft.0.join("options.tsv");
    fs::write(&input, choice.as_bytes())?;
    // This helper only reads two pinned manifests. Mutating helpers below
    // retain the inherited coordinator lock via command().
    let result = Command::new("/bin/nit")
        .arg("source-plan")
        .args(SIGNED)
        .args(["--nith-stdin", "--print-lock", "--binary", "hello"])
        .env_clear()
        .stdin(fs::File::open(input)?)
        .output()?;
    let _ = io::stderr().write_all(&result.stderr);
    require(result.status.success(), "source selection failed")?;
    let catalog = bytes(Path::new(CATALOG))?;
    let profile = if variants()? {
        if result.stdout == bytes(Path::new("/etc/nit/hex.lock"))? {
            "/etc/nit/hex.nith"
        } else {
            require(
                result.stdout == bytes(Path::new("/etc/nit/c.lock"))?,
                "unexpected variant selection",
            )?;
            "/etc/nit/c.nith"
        }
    } else if result.stdout == catalog {
        "/etc/nit/header.nith"
    } else {
        require(
            result.stdout == bytes(Path::new("/etc/nit/without-header.lock"))?,
            "unexpected component selection",
        )?;
        "/etc/nit/mixed.nith"
    };
    fs::write(draft.0.join(ENTRY), bytes(Path::new(profile))?)?;
    fs::write(draft.0.join("catalog.lock"), catalog)?;
    context::compile(&draft)?;
    require(
        result.stdout == bytes(&draft.0.join("export/nit.lock"))?,
        "compiled profile differs from the signed source selection",
    )?;
    Ok(draft)
}

pub(super) fn nit(args: &[&str]) -> io::Result<String> {
    match args {
        ["list", "--lock", _] => return command("/bin/nit", args),
        ["plan" | "select" | "switch", _] | ["verify"] => {}
        _ => return Err(io::Error::other("unknown source profile operation")),
    }
    let mut request = vec!["source-profile", "--root", PACKAGES];
    request.extend_from_slice(SIGNED);
    request.extend_from_slice(&[
        "--build-system",
        TARGET,
        "--system",
        TARGET,
        "--package",
        if variants()? {
            "xxd-render"
        } else {
            "xxd-include"
        },
    ]);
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
