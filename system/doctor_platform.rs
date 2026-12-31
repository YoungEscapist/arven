use std::fs;
use std::os::unix::fs::MetadataExt;
use std::str;

const STATE: &[u8] = b"/state";

pub(super) fn check() -> [bool; 4] {
    [
        fs::read("/proc/sys/kernel/osrelease").is_ok_and(|value| value == b"7.4.0\n"),
        fs::read("/proc/1/comm").is_ok_and(|value| value == b"ninit\n"),
        fs::read("/proc/thread-self/status").is_ok_and(|status| no_new_privs(&status)),
        state_is_encrypted() == Some(true),
    ]
}

fn no_new_privs(status: &[u8]) -> bool {
    status
        .split(|&byte| byte == b'\n')
        .find_map(|line| line.strip_prefix(b"NoNewPrivs:"))
        .is_some_and(|value| value.trim_ascii() == b"1")
}

fn has_rw(options: &[u8]) -> bool {
    let flags = options.split(|&byte| byte == b',');
    flags.clone().any(|flag| flag == b"rw") && !flags.into_iter().any(|flag| flag == b"ro")
}

fn state_device(mountinfo: &[u8]) -> Option<(u32, u32)> {
    let mut device = None;
    for line in mountinfo.split(|&byte| byte == b'\n') {
        let mut fields = line.split(|&byte| byte == b' ');
        let Some(numbers) = fields.nth(2) else {
            continue;
        };
        let root = fields.next();
        if fields.next() != Some(STATE) {
            continue;
        }
        let mount_options = fields.next()?;
        // A stacked mount or a bind of a subdirectory is ambiguous here.
        if device.is_some() || root != Some(b"/") || !has_rw(mount_options) {
            return None;
        }
        fields.find(|field| *field == b"-")?;
        if fields.next()? != b"ext4" {
            return None;
        }
        fields.next()?; // mount source, which can use any alias for the block node
        if !has_rw(fields.next()?) {
            return None;
        }
        let (major, minor) = str::from_utf8(numbers).ok()?.split_once(':')?;
        device = Some((major.parse().ok()?, minor.parse().ok()?));
    }
    device
}

fn linux_device(major: u32, minor: u32) -> Option<u64> {
    // Linux encodes a 12-bit major and 20-bit minor in the stat device number.
    if major >= 1 << 12 || minor >= 1 << 20 {
        return None;
    }
    Some(u64::from(
        (major << 8) | ((minor & !0xff) << 12) | (minor & 0xff),
    ))
}

fn workstation_mapping(name: &[u8], uuid: &[u8]) -> bool {
    name == b"nx-state\n"
        && uuid
            .strip_prefix(b"CRYPT-LUKS2-")
            .and_then(|value| value.strip_suffix(b"-nx-state\n"))
            .is_some_and(|value| value.len() == 32 && value.iter().all(u8::is_ascii_hexdigit))
}

fn state_is_encrypted() -> Option<bool> {
    let (major, minor) = state_device(&fs::read("/proc/self/mountinfo").ok()?)?;
    let state = fs::symlink_metadata("/state").ok()?;
    if !state.is_dir() || state.dev() != linux_device(major, minor)? {
        return Some(false);
    }
    let block = format!("/sys/dev/block/{major}:{minor}");
    let name = fs::read(format!("{block}/dm/name")).ok()?;
    let uuid = fs::read(format!("{block}/dm/uuid")).ok()?;
    if !workstation_mapping(&name, &uuid) {
        return Some(false);
    }
    // Installed Workstation opens its LUKS2 data partition directly as nx-state.
    let mut slaves = fs::read_dir(format!("{block}/slaves")).ok()?;
    let slave = slaves.next()?.ok()?;
    Some(slaves.next().is_none() && fs::read(slave.path().join("partition")).ok()? == b"2\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    const MOUNT: &[u8] =
        b"12 1 253:257 / /state rw,nosuid shared:5 - ext4 /dev/dm-1 rw,errors=remount-ro\n";

    #[test]
    fn current_thread_has_no_new_privs() {
        assert!(no_new_privs(b"Name:\tnixith\nNoNewPrivs:\t1\n"));
        assert!(!no_new_privs(b"NoNewPrivs:\t0\n"));
        assert!(!no_new_privs(b"NoNewPrivs:\t10\n"));
        assert!(!no_new_privs(b"OtherNoNewPrivs:\t1\n"));
    }

    #[test]
    fn finds_only_the_exact_mount_and_accepts_unrelated_bytes() {
        let other = b"11 1 0:23 / /state-extra\xff rw - tmpfs tmpfs rw\n";
        assert_eq!(state_device(other), None);
        assert_eq!(
            state_device(&[&other[..], MOUNT].concat()),
            Some((253, 257))
        );
        assert_eq!(state_device(&[MOUNT, MOUNT].concat()), None);
        assert_eq!(linux_device(253, 257), Some(0x10fd01));
        assert_eq!(linux_device(4096, 1), None);
        assert_eq!(linux_device(253, 1048576), None);
    }

    #[test]
    fn rejects_read_only_subdirectory_and_other_filesystems() {
        for line in [
            "12 1 253:1 / /state ro - ext4 /dev/dm-1 rw",
            "12 1 253:1 / /state rw - ext4 /dev/dm-1 ro",
            "12 1 253:1 / /state rw - ext4 /dev/dm-1 rw,ro",
            "12 1 253:1 /user /state rw - ext4 /dev/dm-1 rw",
            "12 1 253:1 / /state rw - tmpfs tmpfs rw",
            "12 1 253:1 / /state rw - ext4 /dev/dm-1",
        ] {
            assert_eq!(state_device(line.as_bytes()), None);
        }
    }

    #[test]
    fn mapping_must_have_the_expected_name_and_luks2_uuid() {
        let uuid = b"CRYPT-LUKS2-0123456789abcdef0123456789abcdef-nx-state\n";
        assert!(workstation_mapping(b"nx-state\n", uuid));
        assert!(!workstation_mapping(b"other\n", uuid));
        for uuid in [
            "CRYPT-LUKS1-0123456789abcdef0123456789abcdef-nx-state\n",
            "CRYPT-LUKS2-0123456789abcdef0123456789abcdef-other\n",
            "CRYPT-LUKS2-0123456789abcdef-nx-state\n",
            "CRYPT-LUKS2-0123456789abcdef0123456789abcdeg-nx-state\n",
        ] {
            assert!(!workstation_mapping(b"nx-state\n", uuid.as_bytes()));
        }
    }
}
