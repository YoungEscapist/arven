//! Unprivileged policy inspector. There is deliberately no command runner or password input.
#[cfg(any(access_review_guest, access_system_audit))]
mod audit;
mod diff;
mod input;
mod policy;
mod proposal;
#[cfg(access_review_guest)]
mod review;

use input::read;
use nith_lang::access as nith_access;
use policy::{Policy, Verdict};
use std::env;
use std::io::{self, Write};
use std::process::ExitCode;

const HELP: &str = "doas-rs · offline policy simulator\n\
    doas-rs [--plan FILE --passwd FILE] check\n\
    doas-rs [--plan FILE --passwd FILE] explain FROM AS -- /absolute/command [ARG ...]\n\
    doas-rs list-self\n\
    doas-rs diff-self [--nith] FILE [-- /absolute/command [ARG ...]]\n\
    doas-rs diff-self --between-nith BEFORE AFTER [-- /absolute/command [ARG ...]]\n\
    doas-rs example-self [--provider doas-rs|sudo-rs|none]\n\
    doas-rs preview-self [--nith] FILE [-- /absolute/command [ARG ...]]\n\
    doas-rs explain-self -- /absolute/command [ARG ...]\n\
    FROM and AS are simulated names. Self modes use this UID and the system passwd database.\n\
    preview-self inspects only the proposed plan, even if the installed plan is stale.\n\
    Nith options read system.access only. Imports and project files are ignored.\n\
    example-self writes a Nith example for this UID. Providers are simulated only.\n\
    --between-nith compares two proposals without reading the installed access plan.\n\
    diff-self exits 0 for no change, 1 for a difference and 2 for an error.\n\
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

fn example(passwd: &[u8], uid: u32, options: &[String]) -> Result<String, String> {
    let provider = match options {
        [] => "doas-rs",
        [flag, name]
            if flag == "--provider" && matches!(name.as_str(), "doas-rs" | "sudo-rs" | "none") =>
        {
            name
        }
        _ => return Err("invalid request, use --help".into()),
    };
    // accounts() accepts only a restricted ASCII login and verifies that the
    // mapping is unique. Never substitute USER, an argument or a display name.
    let login = nith_access::accounts(passwd)?
        .into_iter()
        .find_map(|(name, id)| (id == uid && (1000..=59999).contains(&id)).then_some(name))
        .ok_or("no regular account for current uid")?;
    // A disabled policy has no rules or account dependency.
    if provider == "none" {
        return Ok(
            r#"# Example for the offline simulator. No rules are applied.
system {
    hostname = "example"
    init = ninit
    access = { provider = none }
}

target boot {}
"#
            .into(),
        );
    }
    Ok(format!(
        r#"# Example for the offline simulator. No rules are applied.
system {{
    hostname = "example"
    init = ninit
    etc = ["passwd"]
    access = {{
        provider = {provider}
        permit = [["{login}", "root", "/bin/id", "-u"]]
        deny = [["{login}", "root", "/bin/sh"]]
    }}
}}

target boot {{}}
"#
    ))
}

#[test]
fn example_selects_a_unique_regular_account() {
    let accounts = b"root:x:0:0::/:/bin/sh\nunix_1:x:1000:1000:Private:/a:/bin/sh\nlast:x:59999:42::/b:/bin/sh\nother:x:60000:7::/c:/bin/sh\n";
    let text = example(accounts, 1000, &[]).unwrap();
    assert!(text.contains(r#"["unix_1", "root", "/bin/id", "-u"]"#));
    assert!(!text.contains("Private") && !text.contains("last"));
    assert!(example(accounts, 59999, &[]).unwrap().contains("\"last\""));
    for uid in [0, 999, 1001, 60000] {
        assert!(example(accounts, uid, &[]).is_err());
    }
    for line in [
        "other_2:x:1000:1::/:/bin/sh\n",
        "unix_1:x:1001:1::/:/bin/sh\n",
        "broken\":x:1001:1::/:/bin/sh\n",
    ] {
        assert!(example(&[accounts.as_slice(), line.as_bytes()].concat(), 1000, &[]).is_err());
    }
}

#[test]
fn example_providers_are_explicit_and_never_interpolate_arbitrary_text() {
    let passwd = b"root:x:0:0::/:/bin/sh\nanna:x:1000:1000::/home/anna:/bin/sh\n";
    let select = |value: &str| example(passwd, 1000, &["--provider".into(), value.into()]);
    let legacy = example(passwd, 1000, &[]).unwrap();
    assert_eq!(select("doas-rs").unwrap(), legacy);
    assert_eq!(
        select("sudo-rs").unwrap(),
        legacy.replace("doas-rs", "sudo-rs")
    );
    let disabled = select("none").unwrap();
    assert!(disabled.contains("access = { provider = none }"));
    for token in ["permit", "deny", "anna", "passwd"] {
        assert!(!disabled.contains(token));
    }
    for value in ["", "sudo", "none }", "doas-rs\n", "--provider"] {
        assert!(select(value).is_err());
    }
    assert!(example(passwd, 0, &["--provider".into(), "none".into()]).is_err());
    assert!(example(passwd, 1000, &["--user".into(), "sudo-rs".into()]).is_err());
}

fn list(out: &mut impl Write, policy: &Policy, uid: u32) -> Result<u8, String> {
    let mut rows = policy.rules_for_uid(uid).peekable();
    if rows.peek().is_none() {
        let reason = policy.explain_uid(uid, &[]).reason;
        writeln!(out, "deny: {reason}").map_err(|e| e.to_string())?;
        return Ok(1);
    }
    writeln!(
        out,
        "simulation: {} uid={uid} (no execution)",
        policy.provider
    )
    .map_err(|e| e.to_string())?;
    for (permit, rule) in rows {
        let action = if permit { "authenticate" } else { "deny" };
        // Preserve argv boundaries including spaces, quotes and empty strings.
        writeln!(out, "{action} {} {:?}", rule[1], &rule[2..]).map_err(|e| e.to_string())?;
    }
    Ok(0)
}

fn policies(
    comparison: &proposal::Comparison<'_>,
) -> Result<(Policy, Policy, &'static str), String> {
    // Both tables resolve names against the same trusted account snapshot.
    let passwd = read("/etc/passwd", true)?;
    let (before, scope) = match &comparison.before {
        Some(first) => (
            first.load(&passwd)?,
            "Nith  two proposals, system.access only (imports ignored)\n",
        ),
        None => (
            Policy::parse(&read("/etc/nixith/access.plan", true)?, &passwd)?,
            comparison.after.scope(),
        ),
    };
    let after = comparison.after.load(&passwd)?;
    Ok((before, after, scope))
}

fn inspect(out: &mut impl Write) -> Result<u8, String> {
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
    #[cfg(access_review_guest)]
    if args.is_empty() {
        return review::run(out, uid, group);
    }
    if args == ["--help"] {
        writeln!(out, "{HELP}").map_err(|e| e.to_string())?;
        #[cfg(access_system_audit)]
        writeln!(out, "{}", audit::installed::HELP).map_err(|e| e.to_string())?;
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
            writeln!(
                out,
                "valid simulation: {} ({} rules)",
                policy.provider,
                policy.len()
            )
            .map_err(|e| e.to_string())?;
            return Ok(0);
        }
        [op, args @ ..] if op == "diff-self" && system => {
            let comparison = proposal::comparison(args)?;
            let (before, after, scope) = policies(&comparison)?;
            let (code, report) = match comparison.request {
                Some(request) => diff::request(&before, &after, uid, request)?,
                None => diff::render(&before, &after, uid),
            };
            write!(out, "{scope}{report}").map_err(|e| e.to_string())?;
            return Ok(code);
        }
        #[cfg(access_system_audit)]
        [op, args @ ..] if op == "audit-self" && system => {
            if let Some((pair, details)) = audit::installed::comparison(args)? {
                let (before, after, scope) = policies(&pair)?;
                let (code, report) = audit::installed::compare(&before, &after, uid, details)?;
                let source = if pair.before.is_some() {
                    ""
                } else {
                    "Installed vs proposed\n"
                };
                writeln!(out, "{source}{scope}{report}").map_err(|e| e.to_string())?;
                return Ok(code);
            }
            let (origin, policy) = if args.is_empty() {
                ("Installed plan", load()?)
            } else {
                let source = audit::installed::arguments(args)?;
                let passwd = read("/etc/passwd", true)?;
                let origin = if source.scope().is_empty() {
                    "Proposed plan"
                } else {
                    "Nith proposal, system.access only (imports ignored)"
                };
                (origin, source.load(&passwd)?)
            };
            let report = audit::installed::check(&policy, uid)?;
            writeln!(out, "{origin}\n{report}").map_err(|e| e.to_string())?;
            return Ok(0);
        }
        [op] if op == "list-self" && system => {
            return list(out, &load()?, uid);
        }
        [op, options @ ..] if op == "example-self" && system => {
            let text = example(&read("/etc/passwd", true)?, uid, options)?;
            out.write_all(text.as_bytes()).map_err(|e| e.to_string())?;
            return Ok(0);
        }
        [op, args @ ..] if op == "preview-self" && system => {
            let (source, query) = proposal::arguments(args)?;
            let argv = proposal::query(query)?;
            // The installed plan may refer to a now-renamed login. Resolve
            // every subject in the proposal against the real account file.
            let passwd = read("/etc/passwd", true)?;
            let proposal = source.load(&passwd)?;
            writeln!(
                out,
                "{}proposal only: uid={uid} (not applied)",
                source.scope()
            )
            .map_err(|e| e.to_string())?;
            let Some(argv) = argv else {
                return list(out, &proposal, uid);
            };
            let answer = proposal.explain_uid(uid, argv);
            (proposal, answer)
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
            writeln!(
                out,
                "simulation: {}: {} (not executed)",
                policy.provider, answer.reason
            )
            .map_err(|e| e.to_string())?;
            Ok(0)
        }
        Verdict::Deny => {
            writeln!(out, "deny: {}", answer.reason).map_err(|e| e.to_string())?;
            Ok(1)
        }
        Verdict::Allow => Err("unexpected authenticated request".into()),
    }
}

// Buffer the bounded report before touching stdout, so validation errors cannot
// produce partial reports and a closed consumer never triggers println!'s panic.
fn write_report(out: &mut impl Write, report: &[u8], code: u8) -> u8 {
    match out.write_all(report) {
        Ok(()) => code,
        Err(error) if error.kind() == io::ErrorKind::BrokenPipe => code,
        Err(_) => 2,
    }
}

fn main() -> ExitCode {
    let mut report = Vec::new();
    let code = match inspect(&mut report) {
        Ok(code) => write_report(&mut io::stdout().lock(), &report, code),
        Err(error) => {
            let _ = writeln!(io::stderr().lock(), "deny: {error}");
            2
        }
    };
    ExitCode::from(code)
}

#[test]
fn closed_output_pipe_is_quiet() {
    struct Closed;
    impl Write for Closed {
        fn write(&mut self, _: &[u8]) -> io::Result<usize> {
            Err(io::Error::from(io::ErrorKind::BrokenPipe))
        }
        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }
    for code in [0, 1, 2] {
        assert_eq!(write_report(&mut Closed, b"simulation\n", code), code);
    }
}
