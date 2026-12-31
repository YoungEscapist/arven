//! Small public Workstation header shared by the wizard and installed user client.
use std::collections::BTreeMap;
use std::io;

pub(super) fn keyboards() -> impl Iterator<Item = &'static str> {
    include_str!("keymaps.txt").lines()
}

pub(super) fn locales() -> impl Iterator<Item = &'static str> {
    std::iter::once("C.UTF-8").chain(include_str!("locales.txt").lines())
}

pub(super) fn valid_host(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 63
        && !name.starts_with('-')
        && !name.ends_with('-')
        && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
}

// Bit positions are persisted by the installer. Headers use ASCII order.
pub(super) const PERSONAL_EXTRAS: [&str; 8] = [
    "jq",
    "fd",
    "tree",
    "file",
    "fzf",
    "hyperfine",
    "micro",
    "which",
];

#[cfg(test)]
pub(super) const PERSONAL: [&str; 8] = [
    "none",
    "jq",
    "fd",
    "fd,jq",
    "tree",
    "jq,tree",
    "fd,tree",
    "fd,jq,tree",
];

pub(super) fn personal(mask: u8) -> String {
    if mask == 0 {
        return "none".into();
    }
    let mut names: Vec<_> = PERSONAL_EXTRAS
        .into_iter()
        .enumerate()
        .filter_map(|(bit, name)| (mask & (1 << bit) != 0).then_some(name))
        .collect();
    names.sort_unstable();
    names.join(",")
}

pub(super) fn personal_mask(value: &str) -> Option<u8> {
    if value == "none" {
        return Some(0);
    }
    let mut mask = 0;
    for name in value.split(',') {
        let bit = PERSONAL_EXTRAS.iter().position(|&extra| extra == name)?;
        mask |= 1 << bit;
    }
    (personal(mask) == value).then_some(mask)
}

pub(super) const KEYS: [&str; 8] = [
    "language",
    "locale",
    "timezone",
    "keyboard",
    "network",
    "utilities",
    "shell",
    "personal",
];

#[derive(Debug, Eq, PartialEq)]
pub(super) struct Defaults<'a> {
    pub host: &'a str,
    pub desktop: &'a str,
    pub setup: BTreeMap<&'a str, &'a str>,
}

pub(super) fn static_address(value: &str) -> Option<&str> {
    value
        .strip_prefix("static ")
        .filter(|s| crate::ipv4::valid(s))
}

// Parse just the installer header. Never accept extra fields or shell commands.
pub(super) fn parse<'a>(text: &'a str, zones: &[String]) -> io::Result<Defaults<'a>> {
    let bad = || io::Error::other("invalid Nith installer defaults");
    let mut lines = text.strip_suffix('\n').ok_or_else(bad)?.split('\n');
    let with_setup = match lines.next() {
        Some("nith-system-1") => false,
        Some("nith-system-2") => true,
        _ => return Err(bad()),
    };
    let host = lines
        .next()
        .and_then(|s| s.strip_prefix("hostname\t"))
        .ok_or_else(bad)?;
    if !valid_host(host) || lines.next() != Some("init\tninit") {
        return Err(bad());
    }
    let desktop = lines
        .next()
        .and_then(|s| s.strip_prefix("desktop\t"))
        .ok_or_else(bad)?;
    if !matches!(desktop, "console" | "iwc") {
        return Err(bad());
    }
    let mut setup = BTreeMap::new();
    let mut keys = KEYS.into_iter();
    for line in lines {
        let (key, value) = line
            .strip_prefix("setup\t")
            .and_then(|s| s.split_once('\t'))
            .ok_or_else(bad)?;
        if !keys.any(|name| name == key)
            || !match key {
                "language" => matches!(value, "ru" | "en"),
                "locale" => locales().any(|name| name == value),
                "timezone" => zones.iter().any(|name| name == value),
                "keyboard" => keyboards().any(|name| name == value),
                "network" => matches!(value, "dhcp" | "manual") || static_address(value).is_some(),
                "utilities" => matches!(value, "uutils" | "busybox"),
                "shell" => matches!(value, "brush" | "busybox"),
                "personal" => personal_mask(value).is_some(),
                _ => false,
            }
        {
            return Err(bad());
        }
        setup.insert(key, value);
    }
    if with_setup == setup.is_empty() {
        return Err(bad());
    }
    Ok(Defaults {
        host,
        desktop,
        setup,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    const V1: &str = "nith-system-1\nhostname\tDesk-7\ninit\tninit\ndesktop\tiwc\n";
    const V2: &str = "nith-system-2\nhostname\tDesk-7\ninit\tninit\ndesktop\tconsole\n";

    #[test]
    fn original_header_keeps_the_old_defaults() {
        let old = parse(V1, &[]).unwrap();
        assert_eq!((old.host, old.desktop), ("Desk-7", "iwc"));
        assert!(old.setup.is_empty());
        for broken in [
            V1.replace("Desk-7", "-desk"),
            V1.replace("ninit", "dinit"),
            V1.replace("iwc", "unknown"),
            V1.replace("iwc", "iwc\nuser\troot"),
            V1.trim_end().to_owned(),
            format!("{V1}setup\tlanguage\tru\n"),
            format!("{V1}disk\tvda\n"),
            format!("{V1}{V1}"),
        ] {
            assert!(parse(&broken, &[]).is_err());
        }
    }

    #[test]
    fn optional_personal_list_is_canonical_and_last() {
        for (mask, value) in PERSONAL.iter().enumerate() {
            assert_eq!(personal(mask as u8), *value);
        }
        assert_eq!(
            personal(u8::MAX),
            "fd,file,fzf,hyperfine,jq,micro,tree,which"
        );
        for (bit, name) in [
            "jq",
            "fd",
            "tree",
            "file",
            "fzf",
            "hyperfine",
            "micro",
            "which",
        ]
        .into_iter()
        .enumerate()
        {
            assert_eq!(personal(1 << bit), name);
        }
        for mask in 0..=u8::MAX {
            let value = personal(mask);
            let input = format!("{V2}setup\tutilities\tuutils\nsetup\tpersonal\t{value}\n");
            let parsed = parse(&input, &[]).unwrap();
            assert_eq!(personal_mask(parsed.setup["personal"]), Some(mask));
        }
        for bad in [
            "",
            "fd,jq,fd",
            "jq,fd",
            "micro,hyperfine,which",
            "file,fzf,file",
            "File",
            "fd, tree",
            "tree,",
            "rq",
            "iso",
            "hello",
            "../fd",
            "none,fd",
            "fd\nsetup\tpersonal\tjq",
            "fd\nsetup\tutilities\tuutils",
        ] {
            assert!(parse(&format!("{V2}setup\tpersonal\t{bad}\n"), &[]).is_err());
        }
    }

    #[test]
    fn shell_and_utilities_are_independent() {
        for shell in ["brush", "busybox"] {
            for utilities in ["uutils", "busybox"] {
                let header = format!("{V2}setup\tutilities\t{utilities}\nsetup\tshell\t{shell}\nsetup\tpersonal\tfd\n");
                let defaults = parse(&header, &[]).unwrap();
                assert_eq!(defaults.setup["shell"], shell);
                assert_eq!(defaults.setup["utilities"], utilities);
            }
        }
        for item in [
            "/bin/brush",
            "bash",
            "brush -i",
            "brush\nsetup\tshell\tbusybox",
            "brush\nsetup\tutilities\tuutils",
        ] {
            assert!(parse(&format!("{V2}setup\tshell\t{item}\n"), &[]).is_err());
        }
    }

    #[test]
    fn only_supported_ordered_setup_choices() {
        let zones = ["UTC".into(), "Europe/Moscow".into()];
        let full = format!("{V2}setup\tlanguage\ten\nsetup\tlocale\tru_RU.UTF-8\nsetup\ttimezone\tEurope/Moscow\nsetup\tkeyboard\tus,de\nsetup\tnetwork\tmanual\n");
        assert_eq!(parse(&full, &zones).unwrap().setup.len(), 5);
        for value in ["uutils", "busybox"] {
            let extended = format!("{full}setup\tutilities\t{value}\n");
            let parsed = parse(&extended, &zones).unwrap();
            assert_eq!(parsed.setup["utilities"], value);
            assert_eq!(parsed.setup.len(), 6);
        }
        assert!(parse(&format!("{V2}setup\tkeyboard\tus\n"), &zones).is_ok());
        for suffix in [
            "",
            "setup\tlanguage\tde\n",
            "setup\tutilities\tcoreutils\n",
            "setup\tutilities\tuutils\nsetup\tutilities\tbusybox\n",
            "setup\tutilities\tuutils\nsetup\tnetwork\tdhcp\n",
            "setup\tlocale\txx_XX.UTF-8\n",
            "setup\ttimezone\tEurope/Unknown\n",
            "setup\tkeyboard\tzz\n",
            "setup\tnetwork\tmanual\r\n",
            "setup\tnetwork\tmanual",
            "setup\tlanguage\tru\nsetup\tlanguage\ten\n",
            "setup\tnetwork\tdhcp\nsetup\tkeyboard\tus\n",
            "setup\tlogin\troot\n",
            "setup\tpassword\tplaceholder\n",
            "setup\tdisk\tvda\n",
            "setup\tkeyboard\tus\nexec\t/bin/sh\n",
        ] {
            assert!(
                parse(&format!("{V2}{suffix}"), &zones).is_err(),
                "{suffix:?}"
            );
        }
    }
}
