//! PAM verifier for isolated tests. One-shot except in the ninit listener fixture.
//! Only the separate doas_action build can signal a single fixed ninit unit.
#[cfg(all(doas_action, not(all(access_console_lab, access_pam_lab))))]
compile_error!("the fixed unit requires the console PAM guest");
#[cfg(all(
    access_paired,
    not(all(access_service, access_pam_lab, doas_action, access_console_lab))
))]
compile_error!("paired decisions are restricted to the managed RAM guest");
#[cfg(doas_action)]
mod action;
#[cfg(doas_action)]
mod changes;
#[cfg(access_paired)]
mod paired;
extern crate nith_access;
#[path = "../../access/input.rs"]
mod input;
mod layout;
#[path = "../../access/policy.rs"]
mod policy;
#[cfg(access_console_lab)]
mod record;
#[cfg(access_service)]
mod service;
#[cfg(doas_action)]
mod unit_snapshot;

use policy::{Policy, Verdict};
use std::fs;
use std::io::{self, Read, Write};
use std::net::Shutdown;
use std::os::fd::AsRawFd;
#[cfg(not(access_service))]
use std::os::unix::fs::{chown, PermissionsExt};
#[cfg(not(access_service))]
use std::os::unix::net::UnixListener;
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::Duration;

const PATH: &str = "/run/nx-verdict";
use layout::ACTION;

unsafe extern "C" {
    fn getuid() -> u32;
    fn geteuid() -> u32;
    fn nx_peer_uid(fd: i32) -> i32;
    fn nx_doas_verify(fd: i32) -> i32;
    #[cfg(doas_action)]
    fn nx_peer_open(fd: i32) -> i32;
}

fn invalid() -> io::Error {
    io::Error::other("invalid verdict test")
}

fn uid() -> io::Result<u32> {
    // SAFETY: Linux getuid and geteuid have no preconditions.
    let (real, effective) = unsafe { (getuid(), geteuid()) };
    if real != effective {
        return Err(invalid());
    }
    Ok(real)
}

fn peer(stream: &UnixStream) -> io::Result<u32> {
    // In the interactive guest the other end is waiting for human input.
    let timeout = Some(Duration::from_secs(if cfg!(access_menu) { 120 } else { 8 }));
    stream.set_read_timeout(timeout)?;
    stream.set_write_timeout(timeout)?;
    // SAFETY: stream owns a connected Unix domain socket throughout the call.
    u32::try_from(unsafe { nx_peer_uid(stream.as_raw_fd()) }).map_err(|_| invalid())
}

#[derive(PartialEq, Eq)]
struct Inputs {
    plan: Vec<u8>,
    passwd: Vec<u8>,
}

impl Inputs {
    fn read() -> Option<Self> {
        Some(Self {
            plan: input::read("/etc/nixith/access.plan", true).ok()?,
            passwd: input::read("/etc/passwd", true).ok()?,
        })
    }

    fn policy(&self) -> Option<Policy> {
        let policy = Policy::parse(&self.plan, &self.passwd).ok()?;
        (policy.provider == "doas-rs" && policy.len() == 2).then_some(policy)
    }
}

// Lab only. Give the guest controller a deterministic point after PAM has
// disposed of its handle. Only a separate, successful release counts.
#[cfg(all(access_console_lab, not(access_menu)))]
fn after_pam() -> bool {
    use std::os::unix::fs::MetadataExt;
    let marker = Path::new("/run/nx-wait-verdict");
    for tick in 0..500 {
        match fs::symlink_metadata(marker) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                if tick != 0 {
                    eprintln!("NX-VERDICT released");
                }
                return true;
            }
            Ok(m) if m.is_file() && m.uid() == 0 && m.nlink() == 1 => {
                if tick == 0 {
                    eprintln!("NX-VERDICT waiting");
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            _ => return false,
        }
    }
    false
}

fn verify(mut stream: UnixStream) -> io::Result<()> {
    let origin = peer(&stream)?;
    #[cfg(access_service)]
    let mut frame = service::Frame::new(&stream);
    #[cfg(not(access_service))]
    let mut frame = &stream;
    let mut size = [0; 2];
    frame.read_exact(&mut size)?;
    // The verification-only protocol must never trigger the diagnostic.
    #[cfg(doas_action)]
    {
        if &size != b"RA" {
            return stream.write_all(b"D");
        }
        frame.read_exact(&mut size)?;
    }
    let length = usize::from(u16::from_be_bytes(size));
    if !(1..=128).contains(&length) {
        return stream.write_all(b"D");
    }
    let mut bytes = vec![0; length];
    frame.read_exact(&mut bytes)?;
    let Ok(body) = std::str::from_utf8(&bytes) else {
        return stream.write_all(b"D");
    };
    let args: Vec<_> = body.split('\0').map(str::to_owned).collect();
    #[cfg(doas_action)]
    let Some(initial_graph) = action::prepare() else {
        eprintln!("NX-UNIT unavailable");
        return stream.write_all(b"D");
    };
    #[cfg(doas_action)]
    let Ok(observation) = changes::Observation::take() else {
        eprintln!("NX-POLICY unavailable");
        return stream.write_all(b"D");
    };
    let Some(initial) = Inputs::read() else {
        return stream.write_all(b"D");
    };
    #[cfg(doas_action)]
    if !observation.unchanged() {
        return stream.write_all(b"D");
    }
    let Some(policy) = initial.policy() else {
        return stream.write_all(b"D");
    };
    let preview = policy.explain_uid(origin, &args);
    eprintln!("NX-PREVIEW {}", preview.reason);
    if origin != 1000 || args != [ACTION, "--uid"] || preview.verdict != Verdict::Authenticate {
        return stream.write_all(b"D");
    }
    #[cfg(access_console_lab)]
    let prior = record::version();
    let verdict = policy.authenticate_uid(origin, &args, |name| {
        // SAFETY: fd stays open for this synchronous PAM conversation.
        name == "demo" && unsafe { nx_doas_verify(stream.as_raw_fd()) == 1 }
    });
    if verdict != Verdict::Allow {
        return stream.write_all(b"N");
    }
    #[cfg(all(access_console_lab, not(access_menu)))]
    if !after_pam() {
        eprintln!("NX-VERDICT checkpoint failed");
        return stream.write_all(b"N");
    }
    // A login prompt can outlive the policy or its account bindings.
    // Serialize the last checks, start and stop with both lab writers.
    #[cfg(doas_action)]
    let Ok(_commit) = record::write_lock() else {
        eprintln!("NX-POLICY unavailable");
        return stream.write_all(b"N");
    };
    #[cfg(doas_action)]
    if !observation.unchanged() {
        eprintln!("NX-POLICY changed");
        return stream.write_all(b"N");
    }
    #[cfg(doas_action)]
    if action::prepare().as_ref() != Some(&initial_graph) {
        eprintln!("NX-UNIT unavailable");
        return stream.write_all(b"N");
    }
    let current = Inputs::read();
    #[cfg(access_console_lab)]
    {
        let now = record::version();
        let facts = [
            current.as_ref().is_some_and(|p| p.plan == initial.plan),
            current.as_ref().is_some_and(|p| p.passwd == initial.passwd),
            prior.is_some() && now.is_some(),
            prior == now,
        ];
        if policy::confirm(verdict, facts) != Verdict::Allow {
            if !facts[0] || !facts[1] {
                eprintln!("NX-POLICY changed");
            } else if !facts[2] {
                eprintln!("NX-VERDICT record unavailable");
            } else if !facts[3] {
                eprintln!("NX-VERDICT version changed");
            }
            return stream.write_all(b"N");
        }
    }
    #[cfg(not(access_console_lab))]
    if current.as_ref() != Some(&initial) {
        eprintln!("NX-POLICY changed");
        return stream.write_all(b"N");
    }
    #[cfg(access_console_lab)]
    eprintln!("NX-VERDICT confirmed");
    #[cfg(doas_action)]
    {
        // SAFETY: stream owns a connected Unix domain socket.
        if unsafe { nx_peer_open(stream.as_raw_fd()) } != 1 {
            eprintln!("NX-UNIT disconnected");
            return Ok(());
        }
        action::diagnose(stream, initial_graph, |client| {
            observation.unchanged()
                && Inputs::read().as_ref() == Some(&initial)
                && prior.is_some()
                && record::version() == prior
                // SAFETY: client owns the connected stream for this check.
                && unsafe { nx_peer_open(client.as_raw_fd()) } == 1
        })
    }
    #[cfg(not(doas_action))]
    stream.write_all(b"A")
}

#[cfg(not(access_service))]
fn once() -> io::Result<()> {
    if uid()? != 0 {
        return Err(invalid());
    }
    #[cfg(doas_action)]
    let _lease = action::acquire()?;
    let listener = UnixListener::bind(PATH)?;
    // Parent /run belongs to root and has mode 0755. Only members of the
    // test group can connect; authorization still uses the per-peer UID.
    chown(PATH, None, Some(1000))?;
    fs::set_permissions(PATH, fs::Permissions::from_mode(0o660))?;
    let (stream, _) = listener.accept()?;
    drop(listener);
    fs::remove_file(PATH)?;
    verify(stream)
}

// The menu can ask for one empty retry. Its normal interactive prompt
// belongs to the distinct, unprivileged terminal client.
#[cfg(access_menu)]
fn retry() -> io::Result<()> {
    if uid()? != 1000
        || !fs::read_to_string("/proc/self/status")?
            .lines()
            .any(|s| s == "NoNewPrivs:\t1")
    {
        return Err(invalid());
    }
    let mut stream = UnixStream::connect(PATH)?;
    service::manager_peer(&stream)?;
    if peer(&stream)? != 0 {
        return Err(invalid());
    }
    let request = b"/libexec/nixith/identity\0--uid";
    stream.write_all(b"RA")?;
    stream.write_all(&(request.len() as u16).to_be_bytes())?;
    stream.write_all(request)?;
    let mut reply = [0];
    stream.read_exact(&mut reply)?;
    let reason = match reply[0] {
        b'D' => "denied-before-pam",
        b'?' => {
            stream.shutdown(Shutdown::Write)?;
            stream.read_exact(&mut reply)?;
            if reply != [b'N'] {
                return Err(invalid());
            }
            "authentication-rejected"
        }
        _ => return Err(invalid()),
    };
    if stream.read(&mut reply)? != 0 || uid()? != 1000 {
        return Err(invalid());
    }
    println!("uid=1000 {reason}");
    Ok(())
}

#[cfg(not(access_menu))]
fn client(case: &str) -> io::Result<()> {
    let before = uid()?;
    if !matches!(before, 1000 | 1001)
        || !fs::read_to_string("/proc/self/status")?
            .lines()
            .any(|s| s == "NoNewPrivs:\t1")
    {
        return Err(invalid());
    }
    let mut stream = UnixStream::connect(PATH)?;
    #[cfg(access_service)]
    service::manager_peer(&stream)?;
    if peer(&stream)? != 0 {
        return Err(invalid());
    }
    #[cfg(access_service)]
    match case {
        "abandon" => return Ok(()),
        "partial" => {
            stream.write_all(b"RA")?;
            std::thread::sleep(Duration::from_millis(1200));
            stream.write_all(&[0])?;
            stream.set_read_timeout(Some(Duration::from_millis(1600)))?;
            if stream.read(&mut [0])? != 0 {
                return Err(invalid());
            }
            println!("uid={before} frame-closed");
            return Ok(());
        }
        _ => {}
    }
    #[cfg(doas_action)]
    if case == "verdict-only" {
        // A legacy request length lacks the distinct action prefix.
        stream.write_all(&30u16.to_be_bytes())?;
        let mut reply = [0];
        stream.read_exact(&mut reply)?;
        if reply[0] != b'D' || stream.read(&mut reply)? != 0 {
            return Err(invalid());
        }
        println!("uid={before} denied-before-pam");
        return Ok(());
    }
    #[cfg(doas_action)]
    stream.write_all(b"RA")?;
    let request = match case {
        #[cfg(doas_action)]
        "disconnect" => b"/libexec/nixith/identity\0--uid".as_slice(),
        #[cfg(access_service)]
        "queued" | "partial-password" | "cancel" => b"/libexec/nixith/identity\0--uid".as_slice(),
        "exact" => b"/libexec/nixith/identity\0--uid".as_slice(),
        "extra" => b"/libexec/nixith/identity\0--uid\0",
        "other" => b"/bin/false",
        "blocked" => b"/bin/sh",
        "bad-utf8" => b"\xff",
        "oversize" => &[b'x'; 129],
        _ => return Err(invalid()),
    };
    stream.write_all(&(request.len() as u16).to_be_bytes())?;
    if request.len() <= 128 {
        stream.write_all(request)?;
    }
    #[cfg(access_service)]
    if case == "queued" {
        eprintln!("NX-CLIENT waiting");
    }
    let mut reply = [0];
    stream.read_exact(&mut reply)?;
    let outcome = match reply[0] {
        b'D' => "denied-before-pam",
        b'N' => "rejected-without-prompt",
        #[cfg(access_service)]
        b'?' if case == "partial-password" => {
            // Keep the write side open after two fragments. The second one
            // must not buy another complete password timeout.
            stream.write_all(b"a")?;
            std::thread::sleep(Duration::from_secs(5));
            stream.write_all(b"b")?;
            stream.set_read_timeout(Some(Duration::from_secs(5)))?;
            stream.read_exact(&mut reply)?;
            if reply != [b'N'] {
                return Err(invalid());
            }
            "password-expired"
        }
        b'?' => {
            // Generated in the guest. Never take a secret from argv or the environment.
            let mut input = io::stdin().lock();
            let mut byte = [0];
            for index in 0..=129 {
                input.read_exact(&mut byte)?;
                if byte[0] == b'\n' {
                    break;
                }
                if index == 129 {
                    return Err(invalid());
                }
                stream.write_all(&byte)?;
            }
            stream.shutdown(Shutdown::Write)?;
            #[cfg(doas_action)]
            if case == "disconnect" {
                return Ok(());
            }
            #[cfg(access_service)]
            if case == "cancel" {
                // A fixture barrier lets the controller release the client
                // only once PID 1 has acknowledged the stop.
                for _ in 0..800 {
                    if !Path::new("/run/nx-keep-client").try_exists()? {
                        return Ok(());
                    }
                    std::thread::sleep(Duration::from_millis(10));
                }
                return Err(invalid());
            }
            stream.read_exact(&mut reply)?;
            match reply[0] {
                #[cfg(not(doas_action))]
                b'A' => "verified-only",
                #[cfg(doas_action)]
                b'R' => "unit-ran",
                b'N' => "authentication-rejected",
                _ => return Err(invalid()),
            }
        }
        _ => return Err(invalid()),
    };
    if uid()? != before || stream.read(&mut reply)? != 0 {
        return Err(invalid());
    }
    println!("uid={before} {outcome}");
    Ok(())
}

fn main() -> io::Result<()> {
    if !Path::new("/run/nx-auth-test").is_file()
        || fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != "NixithAccessLab1"
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || !fs::read_to_string("/proc/cmdline")?
            .split_whitespace()
            .any(|s| s == "nixith.access-test=1")
        || (cfg!(access_menu)
            && !fs::read_to_string("/proc/cmdline")?
                .split_whitespace()
                .any(|s| s == "nixith.access-console=1"))
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || !layout::expected_action()
        || Path::new("/bin/sudo").try_exists()?
    {
        return Err(invalid());
    }
    match std::env::args().skip(1).collect::<Vec<_>>().as_slice() {
        #[cfg(not(access_service))]
        [op] if op == "once" => once(),
        #[cfg(access_service)]
        [op] if op == "serve" => service::serve(),
        #[cfg(doas_action)]
        [op] if op == "revoke" => changes::install(false),
        #[cfg(doas_action)]
        [op] if op == "restore" => changes::install(true),
        #[cfg(not(access_menu))]
        [op, case] if op == "ask" => client(case),
        #[cfg(access_menu)]
        [op] if op == "retry" => retry(),
        _ => Err(invalid()),
    }
}
