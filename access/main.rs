//! Unprivileged policy inspector. There is deliberately no command runner or password input.
mod input;
mod policy;

use input::read;
use policy::{Policy, Verdict};
use std::env;
use std::process::ExitCode;

const HELP: &str = "doas-rs · offline policy simulator\n\
    doas-rs [--plan FILE --passwd FILE] check\n\
    doas-rs [--plan FILE --passwd FILE] explain FROM AS -- /absolute/command [ARG ...]\n\
    doas-rs list-self\n\
    doas-rs explain-self -- /absolute/command [ARG ...]\n\
    FROM and AS are simulated names. list-self and explain-self use this UID and the system plan.\n\
    This program never authenticates or runs commands.";

extern "C" {
    fn getuid() -> u32;
    fn geteuid() -> u32;
    fn getgid() -> u32;
    fn getegid() -> u32;
}

#[test]
fn kernel_refuses_final_symlink() {
    // Exercise the syscall itself, independently of symlink_metadata above it.
    assert_eq!(
        input::open_input("/proc/self/exe")
            .unwrap_err()
            .raw_os_error(),
        Some(40)
    ); // ELOOP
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
        [op] if op == "list-self" && system => {
            let policy = load()?;
            let mut rows = policy.rules_for_uid(uid).peekable();
            if rows.peek().is_none() {
                let reason = policy.explain_uid(uid, &[]).reason;
                println!("deny: {reason}");
                return Ok(1);
            }
            println!("simulation: {} uid={uid} (no execution)", policy.provider);
            for (permit, rule) in rows {
                let action = if permit { "authenticate" } else { "deny" };
                // Preserve argv boundaries including spaces, quotes and empty strings.
                println!("{action} {} {:?}", rule[1], &rule[2..]);
            }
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
