//! Settings shared between the guest wizard and the disk-free terminal tour.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct Settings {
    pub(super) user: String,
    pub(super) host: String,
    pub(super) display: String,
    pub(super) locale: String,
    pub(super) ipv4: String,
    pub(super) zone: String,
    pub(super) language: String,
    pub(super) keyboard: String,
    pub(super) desktop: String,
    pub(super) network: bool,
    pub(super) extras: u8,
    pub(super) utilities: bool,
    pub(super) draft: bool,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            user: "demo".into(),
            host: "nixith".into(),
            display: String::new(),
            locale: "C.UTF-8".into(),
            ipv4: String::new(),
            zone: "UTC".into(),
            language: "ru".into(),
            keyboard: "us,ru".into(),
            desktop: "auto".into(),
            network: true,
            extras: 0,
            utilities: true,
            draft: true,
        }
    }
}

pub(super) const MAPS: [&str; 20] = [
    "us,ru", "us", "us,gb", "us,ua", "us,by", "us,kz", "us,de", "us,fr", "us,es", "us,it", "us,pt",
    "us,br", "us,pl", "us,cz", "us,se", "us,fi", "us,no", "us,dk", "us,tr", "us,jp",
];

pub(super) fn locales() -> impl Iterator<Item = &'static str> {
    std::iter::once("C.UTF-8").chain(include_str!("locales.txt").lines())
}

pub(super) fn valid_display(name: &str) -> bool {
    name.chars().count() <= 48
        && name.trim() == name
        && name.chars().all(|c| {
            c.is_ascii_alphanumeric() || matches!(c, ' ' | '\'' | '.' | '-' | 'А'..='я' | 'ё' | 'Ё')
        })
}

pub(super) fn valid_user(name: &str) -> bool {
    name.len() <= 32
        && name.as_bytes().first().is_some_and(u8::is_ascii_lowercase)
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
        && !matches!(name, "root" | "nobody" | "nogroup")
}

pub(super) fn valid_host(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 63
        && !name.starts_with('-')
        && !name.ends_with('-')
        && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
}
