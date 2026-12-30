//! Unprivileged policy inspector. There is deliberately no command runner or password input.
mod policy;

use nith_access::LIMIT;
use policy::{Policy, Verdict};
use std::env;
use std::fs;
use std::io::Read;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::process::ExitCode;

const HELP: &str = "doas-rs · offline policy simulator\n\
    doas-rs [--plan FILE --passwd FILE] check\n\
    doas-rs [--plan FILE --passwd FILE] explain FROM AS -- /absolute/command [ARG ...]\n\
    doas-rs explain-self -- /absolute/command [ARG ...]\n\
    FROM and AS are simulated account names. explain-self checks this UID against the system plan.\n\
    This program never authenticates or runs commands.";

extern "C" {
    fn getuid() -> u32;
    fn geteuid() -> u32;
    fn getgid() -> u32;
    fn getegid() -> u32;
}

fn open_input(path: &str) -> std::io::Result<fs::File> {
    // Linux UAPI asm/fcntl.h on ARM64 overrides the generic O_NOFOLLOW.
    #[cfg(target_arch = "aarch64")]
    const O_NOFOLLOW: i32 = 1 << 15;
    #[cfg(target_arch = "x86_64")]
    const O_NOFOLLOW: i32 = 1 << 17;
    const O_NONBLOCK: i32 = 1 << 11;
    fs::OpenOptions::new()
        .read(true)
        .custom_flags(O_NOFOLLOW | O_NONBLOCK)
        .open(path)
}

#[test]
fn kernel_refuses_final_symlink() {
    // Exercise the syscall itself, independently of symlink_metadata above it.
    assert_eq!(
        open_input("/proc/self/exe").unwrap_err().raw_os_error(),
        Some(40)
    ); // ELOOP
}

fn read(path: &str, system: bool) -> Result<Vec<u8>, &'static str> {
    let bad = "unavailable or unsafe input file";
    let safe = |meta: &fs::Metadata| {
        meta.is_file()
            && meta.nlink() == 1
            && meta.len() <= LIMIT as u64
            && (!system || (meta.uid() == 0 && meta.mode() & 0o022 == 0))
    };
    let before = fs::symlink_metadata(path).map_err(|_| bad)?;
    if !safe(&before) {
        return Err(bad);
    }
    let mut stream = open_input(path).map_err(|_| bad)?;
    let same = |meta: &fs::Metadata| {
        safe(meta)
            && before.dev() == meta.dev()
            && before.ino() == meta.ino()
            && before.len() == meta.len()
            && before.ctime() == meta.ctime()
            && before.ctime_nsec() == meta.ctime_nsec()
    };
    if !same(&stream.metadata().map_err(|_| bad)?) {
        return Err(bad);
    }
    let mut data = Vec::new();
    stream
        .by_ref()
        .take(LIMIT as u64 + 1)
        .read_to_end(&mut data)
        .map_err(|_| bad)?;
    if data.len() as u64 != before.len() || !same(&stream.metadata().map_err(|_| bad)?) {
        return Err(bad);
    }
    Ok(data)
}

fn inspect() -> Result<u8, String> {
    // Refuse to run as an administrator or under any set-ID wrapper.
    // SAFETY: Linux get[eu]id and get[eg]id have no preconditions or failure cases.
    let (uid, effective, group, egroup) = unsafe { (getuid(), geteuid(), getgid(), getegid()) };
    if uid == 0 || uid != effective || group == 0 || group != egroup {
        return Err("run this simulator without privileges".into());
    }
    let args = env::args_os()
        .skip(1)
        .map(|s| s.into_string().map_err(|_| "expected UTF-8"))
        .collect::<Result<Vec<_>, _>>()?;
    if args == ["--help"] {
        println!("{HELP}");
        return Ok(0);
    }
    let (plan, passwd, rest, system) = match args.as_slice() {
        [a, plan, b, passwd, rest @ ..] if a == "--plan" && b == "--passwd" => {
            (plan.as_str(), passwd.as_str(), rest, false)
        }
        rest => ("/etc/nixith/access.plan", "/etc/passwd", rest, true),
    };
    let load = || -> Result<Policy, String> {
        let raw = read(plan, system)?;
        if raw == nith_access::DISABLED.as_bytes() {
            return Policy::parse(&raw, b"");
        }
        Policy::parse(&raw, &read(passwd, system)?)
    };
    let (policy, answer) = match rest {
        [op] if op == "check" => {
            let policy = load()?;
            println!(
                "valid simulation: {} ({} rules)",
                policy.provider,
                policy.len()
            );
            return Ok(0);
        }
        [op, user, target, dash, path, tail @ ..] if op == "explain" && dash == "--" => {
            let policy = load()?;
            let mut query = vec![user.clone(), target.clone(), path.clone()];
            query.extend_from_slice(tail);
            let answer = policy.explain(&query);
            (policy, answer)
        }
        [op, dash, command @ ..]
            if op == "explain-self" && dash == "--" && system && !command.is_empty() =>
        {
            let policy = load()?;
            let answer = policy.explain_uid(uid, command);
            (policy, answer)
        }
        _ => return Err("invalid request, use --help".into()),
    };
    match answer.verdict {
        Verdict::Authenticate => {
            println!(
                "simulation: {}: {} (not executed)",
                policy.provider, answer.reason
            );
            Ok(0)
        }
        Verdict::Deny => {
            println!("deny: {}", answer.reason);
            Ok(1)
        }
        Verdict::Allow => Err("unexpected authenticated request".into()),
    }
}

fn main() -> ExitCode {
    match inspect() {
        Ok(code) => ExitCode::from(code),
        Err(error) => {
            eprintln!("deny: {error}");
            ExitCode::from(2)
        }
    }
}
