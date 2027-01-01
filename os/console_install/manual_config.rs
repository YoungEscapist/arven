//! Manual live installation accepts only settings owned by the installer.
use crate::choices::Settings;
use crate::defaults::{personal_mask, static_address};
use nith_lang::parser::Declaration;
use std::io::{self, Error, ErrorKind};

fn invalid(message: impl Into<String>) -> Error {
    Error::new(ErrorKind::InvalidData, message.into())
}

fn required<T>(field: Option<T>, name: &str) -> io::Result<T> {
    field.ok_or_else(|| invalid(format!("missing setup.{name}")))
}

pub(super) fn parse(
    text: &str,
    user: &str,
    display: &str,
    zones: &[String],
) -> io::Result<Settings> {
    let items = nith_lang::parser::parse(text).map_err(invalid)?;
    let [item] = items.as_slice() else {
        return Err(invalid("expected exactly one system declaration"));
    };
    let Declaration::System(system) = &item.declaration else {
        return Err(invalid("expected a system declaration"));
    };
    if !system.etc.is_empty() || system.access.is_some() || system.uutils.is_some() {
        return Err(invalid(
            "installation uses the image's etc, access and uutils rules",
        ));
    }
    if system.init != "ninit" || !matches!(system.desktop.as_str(), "console" | "iwc") {
        return Err(invalid(
            "expected init = ninit and desktop = console or iwc",
        ));
    }
    let setup = system
        .setup
        .as_ref()
        .ok_or_else(|| invalid("missing system.setup"))?;
    if required(setup.shell.as_deref(), "shell")? != "brush" {
        return Err(invalid("this image requires setup.shell = brush"));
    }
    let (network, ipv4) = match required(setup.network.as_deref(), "network")? {
        "dhcp" => (true, String::new()),
        "manual" => (false, String::new()),
        value => (
            false,
            static_address(value)
                .ok_or_else(|| invalid("invalid setup.network"))?
                .to_owned(),
        ),
    };
    let utilities = match required(setup.utilities.as_deref(), "utilities")? {
        "uutils" => true,
        "busybox" => false,
        _ => return Err(invalid("invalid setup.utilities")),
    };
    // The language parser sorts package names. The persisted bit order is fixed.
    let personal = required(setup.personal.as_ref(), "personal")?;
    let extras = if personal.is_empty() {
        0
    } else {
        personal_mask(&personal.join(",")).ok_or_else(|| invalid("invalid setup.personal"))?
    };
    let settings = Settings {
        user: user.to_owned(),
        display: display.to_owned(),
        host: system.hostname.clone(),
        desktop: system.desktop.clone(),
        language: required(setup.language.clone(), "language")?,
        locale: required(setup.locale.clone(), "locale")?,
        keyboard: required(setup.keyboard.clone(), "keyboard")?,
        zone: required(setup.timezone.clone(), "timezone")?,
        network,
        ipv4,
        extras,
        utilities,
        draft: false,
    };
    settings.validate(zones)?;
    Ok(settings)
}

#[cfg(test)]
mod tests {
    use super::*;

    const EXAMPLE: &str = include_str!("../configs/console/install.rune");

    fn read(text: &str) -> io::Result<Settings> {
        parse(text, "alex", "Алекс", &["Europe/Moscow".into()])
    }

    #[test]
    fn example_keeps_the_supplied_identity() {
        let settings = read(EXAMPLE).unwrap();
        assert_eq!(settings.user, "alex");
        assert_eq!(settings.display, "Алекс");
        assert_eq!(settings.host, "arven");
        assert_eq!(settings.language, "ru");
        assert_eq!(settings.locale, "ru_RU.UTF-8");
        assert_eq!(settings.zone, "Europe/Moscow");
        assert_eq!(settings.keyboard, "us,ru");
        assert_eq!(settings.desktop, "console");
        assert_eq!(settings.extras, 3);
        assert!(settings.network && settings.ipv4.is_empty());
        assert!(settings.utilities && !settings.draft);
    }

    #[test]
    fn guide_example_uses_the_live_installation_schema() {
        let guide = include_str!("../docs/manual-settings.ru.md");
        let (_, block) = guide.split_once("~~~text\n").unwrap();
        let (example, _) = block.split_once("~~~").unwrap();
        let settings = read(example).unwrap();
        assert_eq!(settings.host, "mintbox");
        assert_eq!(settings.language, "en");
        assert_eq!(settings.locale, "en_US.UTF-8");
        assert_eq!(settings.extras, 7);
        assert!(settings.network && settings.utilities);
        let address = r#"["10.0.2.33/24", "10.0.2.2", "10.0.2.3"]"#;
        assert!(guide.contains(address));
        let settings = read(&example.replace("dhcp", address)).unwrap();
        assert_eq!(settings.ipv4, "10.0.2.33/24 10.0.2.2 10.0.2.3");
        assert!(!settings.network);
    }

    #[test]
    fn explicit_empty_selection_and_manual_network() {
        let text = EXAMPLE
            .replace("[fd, jq]", "[]")
            .replace("dhcp", "manual")
            .replace("language = ru", "language = en")
            .replace("ru_RU", "en_US")
            .replace("desktop = console", "desktop = iwc")
            .replace("utilities = uutils", "utilities = busybox");
        let settings = read(&text).unwrap();
        assert_eq!(settings.language, "en");
        assert_eq!(settings.locale, "en_US.UTF-8");
        assert_eq!(settings.desktop, "iwc");
        assert!(settings.ipv4.is_empty() && !settings.network);
        assert!(!settings.utilities && !settings.draft);
        assert_eq!(settings.extras, 0);
    }

    #[test]
    fn static_network_and_high_package_bits() {
        let text = EXAMPLE
            .replace("dhcp", r#"["10.0.2.15/24", "10.0.2.2", "10.0.2.3"]"#)
            .replace("[fd, jq]", "[which, jq, micro]");
        let settings = read(&text).unwrap();
        assert!(!settings.network);
        assert_eq!(settings.ipv4, "10.0.2.15/24 10.0.2.2 10.0.2.3");
        assert_eq!(settings.extras, 193);
    }

    #[test]
    fn every_setup_field_is_required() {
        for key in crate::defaults::KEYS {
            let line = EXAMPLE
                .lines()
                .find(|line| line.trim_start().starts_with(&format!("{key} =")))
                .unwrap();
            assert!(read(&EXAMPLE.replace(line, "")).is_err(), "{key}");
        }
    }

    #[test]
    fn reject_extra_declarations_and_system_policy_changes() {
        assert!(read(&format!("{EXAMPLE}{EXAMPLE}")).is_err());
        assert!(read(&format!("{EXAMPLE}\nimport \"extra.rune\"")).is_err());
        for declaration in [
            r#"service extra { exec = ["/bin/true"] }"#,
            r#"packages "nit.lock" "x86_64-linux" [fd]"#,
        ] {
            assert!(read(&format!("{EXAMPLE}\n{declaration}")).is_err());
        }
        assert!(read(include_str!("../configs/console/arven.rune")).is_err());
        for field in [r#"etc = ["passwd"]"#, "uutils = [cat]", "access = {}"] {
            assert!(read(&EXAMPLE.replace("setup =", &format!("{field}\n    setup ="))).is_err());
        }
    }

    #[test]
    fn reject_invalid_settings_and_unsupported_choices() {
        for (old, new) in [
            ("ninit", "dinit"),
            ("desktop = console", "desktop = dwr-rattle"),
            ("shell = brush", "shell = busybox"),
            ("[fd, jq]", "[fd, fd]"),
            ("[fd, jq]", "[unknown]"),
            ("us,ru", "unknown"),
            ("ru_RU.UTF-8", "unknown.UTF-8"),
            ("dhcp", r#"["10.0.2.15/24", "192.168.1.1", "10.0.2.3"]"#),
        ] {
            assert!(read(&EXAMPLE.replace(old, new)).is_err(), "{new}");
        }
        assert!(parse(EXAMPLE, "root", "", &["Europe/Moscow".into()]).is_err());
        assert!(parse(EXAMPLE, "alex", "bad\nname", &["Europe/Moscow".into()]).is_err());
        assert!(parse(EXAMPLE, "alex", "", &[]).is_err());
    }
}
