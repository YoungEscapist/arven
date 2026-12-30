//! Installed NixithOS workstation. A single network device, DHCPv4 or static IPv4 and a
//! narrow control interface for the one local account. No shell evaluation.
mod ipv4;

use std::env;
use std::fs::{self, Permissions};
use std::io::{self, Error, Read, Write};
use std::net::Ipv4Addr;
use std::os::fd::FromRawFd;
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const SOCKET: &str = "/run/net.sock";
const LINK: &str = "/sys/class/net/eth0";
const STATE: &str = "/run/net-state";
const BUSYBOX: &str = "/bin/busybox";

fn guard() -> io::Result<()> {
    if fs::metadata("/proc/self")?.uid() != 0
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || fs::read_to_string("/etc/nixith/role")?.trim() != "system"
        || !Path::new("/etc/nixith/workstation").is_file()
    {
        return Err(Error::other(
            "requires the installed NixithOS network service",
        ));
    }
    Ok(())
}

#[derive(Debug, PartialEq)]
struct Lease {
    address: Ipv4Addr,
    prefix: u32,
    gateway: Option<Ipv4Addr>,
    dns: Vec<Ipv4Addr>,
}

fn address(text: &str) -> io::Result<Ipv4Addr> {
    let a: Ipv4Addr = text
        .parse()
        .map_err(|_| Error::other("invalid DHCP address"))?;
    if a.octets()[0] == 0 || a.is_loopback() || a.octets()[0] >= 224 {
        return Err(Error::other("non-unicast DHCP address"));
    }
    Ok(a)
}

fn parse(ip: &str, mask: &str, router: &str, dns: &str) -> io::Result<Lease> {
    let mask: Ipv4Addr = mask
        .parse()
        .map_err(|_| Error::other("invalid subnet mask"))?;
    let bits = u32::from(mask);
    let prefix = bits.leading_ones();
    if prefix == 0 || bits != u32::MAX << (32 - prefix) {
        return Err(Error::other("invalid subnet prefix"));
    }
    let ip = address(ip)?;
    let network = u32::from(ip) & bits;
    let valid = |addr: Ipv4Addr| {
        let v = u32::from(addr);
        v & bits == network && (prefix >= 31 || (v != network && v != network | !bits))
    };
    if !valid(ip) {
        return Err(Error::other("invalid DHCP host address"));
    }
    let gateway = router
        .split_ascii_whitespace()
        .next()
        .map(address)
        .transpose()?;
    if gateway.is_some_and(|gw| gw == ip || !valid(gw)) {
        return Err(Error::other("invalid DHCP router"));
    }
    let dns = dns
        .split_ascii_whitespace()
        .take(3)
        .map(address)
        .collect::<io::Result<Vec<_>>>()?;
    Ok(Lease {
        address: ip,
        prefix,
        gateway,
        dns,
    })
}

fn parse_static(record: &str) -> io::Result<Lease> {
    let invalid = || Error::other("invalid static IPv4 settings");
    let text = record
        .strip_suffix('\n')
        .filter(|text| ipv4::valid(text))
        .ok_or_else(invalid)?;
    let (cidr, servers) = text.split_once(' ').ok_or_else(invalid)?;
    let (ip, prefix) = cidr.split_once('/').ok_or_else(invalid)?;
    let (gateway, dns) = servers.split_once(' ').ok_or_else(invalid)?;
    let prefix = prefix.parse::<u32>().map_err(|_| invalid())?;
    let mask = Ipv4Addr::from(u32::MAX << (32 - prefix));
    parse(ip, &mask.to_string(), gateway, dns)
}

fn static_settings() -> io::Result<Option<Lease>> {
    match fs::read_to_string("/run/nixith-settings/ipv4") {
        Ok(record) => parse_static(&record).map(Some),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error),
    }
}

fn execute(program: &str, args: &[&str]) -> io::Result<()> {
    let status = Command::new(program)
        .args(args)
        .env_clear()
        .env("PATH", "/bin")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .status()?;
    if !status.success() {
        return Err(Error::other(format!("{program} failed ({status})")));
    }
    Ok(())
}

fn write(path: &str, text: &str) -> io::Result<()> {
    let tmp = format!("{path}.next");
    fs::write(&tmp, text)?;
    fs::set_permissions(&tmp, Permissions::from_mode(0o644))?;
    fs::rename(tmp, path)
}

fn clear(mode: &str) -> io::Result<()> {
    let waiting = if mode == "static" {
        "static IPv4"
    } else {
        "DHCP"
    };
    write(STATE, &format!("eth0: waiting for {waiting}\n"))?;
    write("/etc/resolv.conf", "")?;
    execute(
        BUSYBOX,
        &["ip", "-f", "inet", "addr", "flush", "dev", "eth0"],
    )
}

fn apply(lease: &Lease, mode: &str) -> io::Result<()> {
    let addr = format!("{}/{}", lease.address, lease.prefix);
    // Keep live sockets on unchanged DHCP renewals. Static requests reapply the settings.
    let old = fs::read_to_string(STATE).unwrap_or_default();
    let mut report = format!("eth0: {addr} ({mode})\n");
    if let Some(gw) = lease.gateway {
        report.push_str(&format!("Gateway: {gw}\n"));
    }
    let mut resolv = String::new();
    for dns in &lease.dns {
        report.push_str(&format!("DNS: {dns}\n"));
        resolv.push_str(&format!("nameserver {dns}\n"));
    }
    if mode == "static" || old != report {
        clear(mode)?;
        execute(BUSYBOX, &["ip", "addr", "add", &addr, "dev", "eth0"])?;
        if let Some(gw) = lease.gateway {
            execute(
                BUSYBOX,
                &[
                    "ip",
                    "route",
                    "replace",
                    "default",
                    "via",
                    &gw.to_string(),
                    "dev",
                    "eth0",
                ],
            )?;
        }
        write("/etc/resolv.conf", &resolv)?;
        write(STATE, &report)?;
    }
    Ok(())
}

fn event(action: &str) -> io::Result<()> {
    guard()?;
    if env::var("interface").as_deref() != Ok("eth0") {
        return Err(Error::other("unexpected DHCP interface"));
    }
    let var = |name| env::var(name).unwrap_or_default();
    match action {
        "deconfig" | "nak" => clear("DHCPv4"),
        "bound" | "renew" => {
            let lease = parse(&var("ip"), &var("subnet"), &var("router"), &var("dns"));
            if let Err(e) = lease.and_then(|l| apply(&l, "DHCPv4")) {
                clear("DHCPv4")?;
                return Err(e);
            }
            Ok(())
        }
        _ => Ok(()),
    }
}

fn toggle(command: u8) -> io::Result<()> {
    if !Path::new(LINK).is_dir() {
        return Err(Error::other("no Ethernet adapter"));
    }
    if !matches!(command, b'u' | b'd' | b'r') {
        return Err(Error::other("invalid network request"));
    }
    let fixed = if command == b'd' {
        None
    } else {
        static_settings()?
    };
    if command != b'u' || fixed.is_some() {
        // Drain DHCP and any running hook before changing the interface.
        execute(
            "/bin/ninitctl",
            &["-p", "/run/ninitctl", "--ignore-unstarted", "stop", "dhcp"],
        )?;
        if fixed.is_none() {
            clear("DHCPv4")?;
        }
        if command == b'd' {
            execute(BUSYBOX, &["ip", "link", "set", "eth0", "down"])?;
            return write(STATE, "eth0: down\n");
        }
    }
    execute(BUSYBOX, &["ip", "link", "set", "eth0", "up"])?;
    if let Some(lease) = fixed {
        if let Err(error) = apply(&lease, "static") {
            clear("static")?;
            return Err(error);
        }
        return Ok(());
    }
    execute("/bin/ninitctl", &["-p", "/run/ninitctl", "start", "dhcp"])
}

fn serve() -> io::Result<()> {
    guard()?;
    if env::var("UNIT_SV_LISTEN_FD").as_deref() != Ok("4") || !Path::new("/proc/self/fd/4").exists()
    {
        return Err(Error::other("expected the ninit service socket"));
    }
    // ninit transfers the dedicated listening socket on descriptor 4 at exec.
    let listener = unsafe { UnixListener::from_raw_fd(4) };
    listener.set_nonblocking(false)?;
    if listener.local_addr()?.as_pathname() != Some(Path::new(SOCKET)) {
        return Err(Error::other("wrong network endpoint"));
    }
    // The login account can connect. The directory remains root-owned.
    std::os::unix::fs::chown(SOCKET, Some(1000), Some(1000))?;
    fs::set_permissions(SOCKET, Permissions::from_mode(0o600))?;
    if Path::new(LINK).is_dir()
        && !Path::new("/run/safe-profile").exists()
        && !Path::new("/run/nixith-settings/no-dhcp").exists()
    {
        if let Err(error) = toggle(b'u') {
            eprintln!("net: startup: {error}");
        }
    }
    for stream in listener.incoming() {
        let mut connection = stream?;
        connection.set_read_timeout(Some(Duration::from_millis(500)))?;
        let mut cmd = [0];
        if connection.read_exact(&mut cmd).is_ok() {
            let reply = match toggle(cmd[0]) {
                Ok(()) => "ok".to_string(),
                Err(error) => error.to_string(),
            };
            let _ = connection.write_all(reply.as_bytes());
        }
    }
    Ok(())
}

fn client(action: &str) -> io::Result<()> {
    let cmd = match action {
        "up" => Some(b'u'),
        "down" => Some(b'd'),
        "renew" => Some(b'r'),
        "status" | "wait" => None,
        _ => return Err(Error::other("usage: net [status|up|down|renew|wait]")),
    };
    if !Path::new(LINK).is_dir() {
        if action == "status" {
            println!("Offline: no Ethernet adapter. Use --network when starting the VM.");
            return Ok(());
        }
        return Err(Error::other(
            "no Ethernet adapter, start the VM with --network",
        ));
    }
    if let Some(op) = cmd {
        let mut socket = UnixStream::connect(SOCKET)?;
        socket.set_read_timeout(Some(Duration::from_secs(8)))?;
        socket.write_all(&[op])?;
        let mut reply = String::new();
        socket.take(256).read_to_string(&mut reply)?;
        if reply != "ok" {
            return Err(Error::other(format!("network operation failed: {reply}")));
        }
    }
    let deadline = Instant::now() + Duration::from_secs(15);
    loop {
        let state = fs::read_to_string(STATE).unwrap_or_else(|_| "eth0: down\n".into());
        if matches!(action, "status" | "down")
            || state.contains("(DHCPv4)")
            || state.contains("(static)")
        {
            print!("{state}");
            return Ok(());
        }
        if Instant::now() >= deadline {
            return Err(Error::other("no lease yet, check net status"));
        }
        thread::sleep(Duration::from_millis(100));
    }
}

fn main() {
    let args: Vec<_> = env::args().skip(1).collect();
    let result = match args.as_slice() {
        [] => client("status"),
        [action] if action == "--serve" => serve(),
        [flag, action] if flag == "--lease" => event(action),
        [action] => client(action),
        _ => Err(Error::other("usage: net [status|up|down|renew|wait]")),
    };
    if let Err(e) = result {
        eprintln!("net: {e}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn static_settings_require_one_terminated_record() {
        let line = "10.0.2.15/24 10.0.2.2 10.0.2.3";
        let lease = parse_static(&format!("{line}\n")).unwrap();
        assert_eq!(
            lease,
            parse("10.0.2.15", "255.255.255.0", "10.0.2.2", "10.0.2.3").unwrap()
        );
        for record in [
            line.to_string(),
            format!("{line}\r\n"),
            format!("{line}\n\n"),
            format!("{line}\n{line}\n"),
        ] {
            assert!(parse_static(&record).is_err());
        }
    }

    #[test]
    fn normal_and_restricted_networks() {
        let q = parse(
            "10.0.2.15",
            "255.255.255.0",
            "10.0.2.2 10.0.2.5",
            "10.0.2.3 1.1.1.1",
        )
        .unwrap();
        assert_eq!(q.prefix, 24);
        assert_eq!(q.gateway, Some(Ipv4Addr::new(10, 0, 2, 2)));
        assert_eq!(q.dns.len(), 2);
        let local = parse("10.0.2.15", "255.255.255.0", "", "").unwrap();
        assert!(local.gateway.is_none() && local.dns.is_empty());
    }
    #[test]
    fn bad_masks_addresses_and_options() {
        for mask in ["255.0.255.0", "0.0.0.0", "10", "hello"] {
            assert!(parse("10.0.2.15", mask, "", "").is_err());
        }
        for ip in [
            "127.0.0.1",
            "0.0.0.0",
            "10.0.2.0",
            "10.0.2.255",
            "224.1.1.1",
            "1.2.3.400",
            "10.0.2.5/24",
        ] {
            assert!(parse(ip, "255.255.255.0", "", "").is_err());
        }
        for router in ["10.0.2.15", "10.2.3.1", "-f", "10.0.2.1;rm"] {
            assert!(parse("10.0.2.15", "255.255.255.0", router, "").is_err());
        }
        assert!(parse("10.0.2.15", "255.255.255.0", "", "1.2.3.4\nsearch test").is_err());
    }
}
