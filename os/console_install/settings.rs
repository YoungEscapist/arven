//! The installed account has a fixed UID and a stable ninit manager name.
//! Only the authenticated system prepares the public session environment.
use std::fs;
use std::io::{self, Error, ErrorKind};
use std::os::unix::fs::{symlink, PermissionsExt};
use std::path::Path;
use std::process::Command;

const FILE: &str = "/state/settings";
// Keep credential and identity files at their original 256-byte bound.
const MAX_BYTES: usize = 512;
const ZONEINFO: &str = "/usr/share/zoneinfo";
const SESSION: &str = "/run/nixith-settings";

use super::choices::{valid_display, valid_user, Settings};
use super::defaults::{keyboards, locales, personal, valid_host};

pub(super) fn zones() -> io::Result<Vec<String>> {
    let list = fs::read_to_string(Path::new(ZONEINFO).join("zones"))?;
    Ok(list.lines().map(String::from).collect())
}

fn invalid() -> Error {
    Error::new(ErrorKind::InvalidData, "invalid installation settings")
}

impl Settings {
    pub(super) fn validate(&self, catalog: &[String]) -> io::Result<()> {
        if !valid_user(&self.user)
            || !valid_host(&self.host)
            || !catalog.contains(&self.zone)
            || !matches!(self.language.as_str(), "ru" | "en")
            || !keyboards().any(|name| name == self.keyboard)
            || !locales().any(|locale| locale == self.locale)
            || !valid_display(&self.display)
            || (!self.ipv4.is_empty() && (self.network || !crate::ipv4::valid(&self.ipv4)))
            || (self.extras != 0 && self.draft)
            || !matches!(self.desktop.as_str(), "auto" | "iwc" | "console")
            || (!cfg!(workstation) && self.extras > 7)
        {
            return Err(invalid());
        }
        Ok(())
    }

    fn initial_fields(&self) -> String {
        format!(
            "version=1\nuser={}\nhost={}\nzone={}\nlanguage={}\nkeyboard={}\ndesktop={}\nnetwork={}\nextras={}\nutilities={}\ndraft={}\n",
            self.user, self.host, self.zone, self.language, self.keyboard, self.desktop,
            self.network, self.extras, self.utilities, self.draft
        )
    }

    fn encode(&self) -> String {
        format!(
            "{}display={}\nlocale={}\nipv4={}\n",
            self.initial_fields().replacen("version=1", "version=2", 1),
            self.display,
            self.locale,
            self.ipv4
        )
    }

    fn decode(text: &str, catalog: &[String]) -> io::Result<Self> {
        let mut lines = text.lines();
        let mut read = |key: &str| {
            lines
                .next()
                .and_then(|line| line.strip_prefix(key))
                .ok_or_else(invalid)
        };
        let version = read("version=")?;
        if !matches!(version, "1" | "2") {
            return Err(invalid());
        }
        let settings = Self {
            user: read("user=")?.into(),
            host: read("host=")?.into(),
            zone: read("zone=")?.into(),
            language: read("language=")?.into(),
            keyboard: read("keyboard=")?.into(),
            desktop: read("desktop=")?.into(),
            network: read("network=")?.parse().map_err(|_| invalid())?,
            extras: read("extras=")?.parse().map_err(|_| invalid())?,
            utilities: read("utilities=")?.parse().map_err(|_| invalid())?,
            draft: read("draft=")?.parse().map_err(|_| invalid())?,
            display: if version == "1" {
                String::new()
            } else {
                read("display=")?.to_owned()
            },
            locale: if version == "1" {
                "C.UTF-8".into()
            } else {
                read("locale=")?.to_owned()
            },
            ipv4: if version == "1" {
                String::new()
            } else {
                read("ipv4=")?.to_owned()
            },
        };
        settings.validate(catalog)?;
        let canonical = if version == "1" {
            settings.initial_fields()
        } else {
            settings.encode()
        };
        if canonical != text {
            return Err(invalid());
        }
        Ok(settings)
    }

    pub(super) fn save(&self) -> io::Result<()> {
        self.validate(&zones()?)?;
        let text = self.encode();
        if text.len() > MAX_BYTES {
            return Err(invalid());
        }
        super::create(FILE, &text)
    }

    pub(super) fn load() -> io::Result<Self> {
        match super::private_bounded(FILE, MAX_BYTES as u64) {
            Ok(text) => Self::decode(&text, &zones()?),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(Self::default()),
            Err(error) => Err(error),
        }
    }

    pub(super) fn activate(&self) -> io::Result<()> {
        self.validate(&zones()?)?;
        let home = format!("/home/{}", self.user);
        if self.user != "demo" {
            fs::create_dir_all("/home")?;
            symlink("/home/demo", &home)?;
        }
        let display = if self.display.is_empty() {
            &self.user
        } else {
            &self.display
        };
        for (path, record) in [
            (
                "/etc/passwd",
                format!("{}:x:1000:1000:{display}:{home}:/bin/sh", self.user),
            ),
            ("/etc/group", format!("{}:x:1000:", self.user)),
        ] {
            #[cfg(brush_shell)]
            let record = login_record(path, record)?;
            let old = fs::read_to_string(path)?;
            let mut rows = old.lines().filter(|row| row.starts_with("demo:x:1000:"));
            let demo = rows.next().ok_or_else(invalid)?;
            if rows.next().is_some() {
                return Err(invalid());
            }
            publish(path, &old.replacen(demo, &record, 1))?;
        }
        publish("/etc/hostname", &format!("{}\n", self.host))?;
        publish(
            "/etc/hosts",
            &format!(
                "127.0.0.1 localhost {}\n::1 localhost {}\n",
                self.host, self.host
            ),
        )?;
        if !Command::new("/bin/busybox")
            .args(["hostname", &self.host])
            .status()?
            .success()
        {
            return Err(Error::other("cannot set hostname"));
        }
        let localtime = "/etc/localtime.next";
        symlink(Path::new(ZONEINFO).join(&self.zone), localtime)?;
        fs::rename(localtime, "/etc/localtime")?;

        fs::create_dir(SESSION)?;
        fs::set_permissions(SESSION, fs::Permissions::from_mode(0o755))?;
        for (name, value) in [
            ("user", &self.user),
            ("host", &self.host),
            ("language", &self.language),
            ("locale", &self.locale),
            ("keyboard", &self.keyboard),
            ("desktop", &self.desktop),
            ("zone", &self.zone),
        ] {
            publish(&format!("{SESSION}/{name}"), &format!("{value}\n"))?;
        }
        // Keep the installed preference independent of a one-boot recovery shell.
        let utilities = if self.utilities { "uutils" } else { "busybox" };
        publish(&format!("{SESSION}/utilities"), &format!("{utilities}\n"))?;
        // Only projects that declare setup.personal opt into round-tripping
        // this installer choice. Never inspect a login's mutable package files.
        if Path::new("/etc/nixith/personal.default").try_exists()? {
            let selection = if self.draft {
                "iso".into()
            } else {
                personal(self.extras)
            };
            let path = format!("{SESSION}/personal");
            super::create(&path, &format!("{selection}\n"))?;
            std::os::unix::fs::chown(&path, None, Some(1000))?;
            fs::set_permissions(&path, fs::Permissions::from_mode(0o440))?;
        }
        if !self.ipv4.is_empty() {
            publish(&format!("{SESSION}/ipv4"), &format!("{}\n", self.ipv4))?;
        } else if !self.network {
            publish(&format!("{SESSION}/no-dhcp"), "")?;
        }
        Ok(())
    }
}

fn publish(path: &str, text: &str) -> io::Result<()> {
    let temp = format!("{path}.next");
    fs::write(&temp, text)?;
    fs::set_permissions(&temp, fs::Permissions::from_mode(0o644))?;
    fs::rename(temp, path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn account_and_machine_names() {
        for name in ["demo", "a", "alice_1", "alex-2"] {
            assert!(valid_user(name));
        }
        for name in [
            "", "root", "nobody", "nogroup", "9user", "-a", ".profile", "a:b", "a/b", "a\nb",
            "Иван",
        ] {
            assert!(!valid_user(name));
        }
        assert!(valid_user(&"a".repeat(32)));
        assert!(!valid_user(&"a".repeat(33)));
        assert!(valid_host("Desk-17"));
        assert!(valid_host(&"x".repeat(63)));
        for name in ["", "-a", "a-", "a.b", "a b", "foo:bar", "a\nb", "a_b"] {
            assert!(!valid_host(name));
        }
        assert!(!valid_host(&"x".repeat(64)));
    }

    #[test]
    fn account_settings_round_trip() {
        let catalog = vec!["UTC".into(), "Europe/Moscow".into()];
        let defaults = Settings::default();
        let chosen = Settings {
            user: "alice".into(),
            display: "Анна Яковлева".into(),
            locale: "ru_RU.UTF-8".into(),
            ipv4: "10.0.2.15/24 10.0.2.2 10.0.2.3".into(),
            host: "Desk-17".into(),
            zone: "Europe/Moscow".into(),
            language: "en".into(),
            keyboard: "us,de".into(),
            desktop: "console".into(),
            network: false,
            extras: 7,
            utilities: false,
            draft: false,
        };
        let initial = defaults.initial_fields();
        assert_eq!(Settings::decode(&initial, &catalog).unwrap(), defaults);
        for settings in [defaults, chosen] {
            let text = settings.encode();
            assert!(text.len() <= MAX_BYTES);
            assert_eq!(Settings::decode(&text, &catalog).unwrap(), settings);
            assert!(Settings::decode(&text[..text.len() - 1], &catalog).is_err());
            assert!(Settings::decode(&format!("{text}user=other\n"), &catalog).is_err());
        }
    }

    #[test]
    fn longest_settings_fit_private_file() {
        let settings = Settings {
            user: "a".repeat(32),
            display: "а".repeat(48),
            locale: "nl_NL.UTF-8".into(),
            ipv4: "192.168.100.215/24 192.168.100.254 192.168.100.253".into(),
            host: "h".repeat(63),
            zone: "America/Argentina/Buenos_Aires".into(),
            desktop: "console".into(),
            network: false,
            extras: if cfg!(workstation) { u8::MAX } else { 7 },
            utilities: false,
            draft: false,
            ..Settings::default()
        };
        let text = settings.encode();
        assert!(text.len() <= MAX_BYTES);
        assert_eq!(
            Settings::decode(&text, std::slice::from_ref(&settings.zone)).unwrap(),
            settings
        );
    }

    #[test]
    fn package_masks_round_trip_and_exclude_the_iso_profile() {
        let catalog = ["UTC".into()];
        let mut settings = Settings::default();
        for mask in 0..=u8::MAX {
            settings.extras = mask;
            for draft in [false, true] {
                settings.draft = draft;
                let supported = (cfg!(workstation) || mask <= 7) && (mask == 0 || !draft);
                for text in [settings.initial_fields(), settings.encode()] {
                    let decoded = Settings::decode(&text, &catalog);
                    if supported {
                        assert_eq!(decoded.unwrap(), settings);
                    } else {
                        assert!(decoded.is_err(), "mask {mask}, ISO profile {draft}");
                    }
                }
            }
        }
    }

    #[test]
    fn reject_invalid_settings() {
        let catalog = vec!["UTC".into()];
        let text = Settings::default().encode();
        for (old, new) in [
            ("version=2", "version=3"),
            ("locale=C.UTF-8", "locale=../../etc"),
            ("display=", "display=bad:name"),
            ("display=", "display=X\nuser=admin"),
            ("display=", "display=tab\t"),
            ("ipv4=", "ipv4=10.0.2.15/24 10.0.2.2 10.0.2.3"),
            ("ipv4=", "ipv4=aaa"),
            ("user=demo", "user=root"),
            ("host=nixith", "host=-host"),
            ("zone=UTC", "zone=../../etc/passwd"),
            ("language=ru", "language=fr"),
            ("keyboard=us,ru", "keyboard=ru"),
            ("desktop=auto", "desktop=other"),
            ("network=true", "network=1"),
            ("extras=0", "extras=256"),
            ("extras=0", "extras=-1"),
            ("utilities=true", "utilities=0"),
            ("draft=true", "draft=0"),
        ] {
            assert!(Settings::decode(&text.replace(old, new), &catalog).is_err());
        }
    }
}

#[cfg(brush_shell)]
fn login_record(path: &str, record: String) -> io::Result<String> {
    if path == "/etc/passwd" && !Path::new("/run/safe-profile").try_exists()? {
        let login = record.strip_suffix("/bin/sh").ok_or_else(invalid)?;
        return Ok(format!("{login}/bin/brush"));
    }
    Ok(record)
}
