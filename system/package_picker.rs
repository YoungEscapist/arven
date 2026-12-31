//! Choose local personal packages without activating a generation.
//! The picker never runs an editor, parses Nith itself or invokes a package.
use super::{
    bytes, command_output, context, difference, journal, require, rewrite, role_table, source,
    Baseline, Draft, Roles, ENTRY, PROJECT,
};
use crate::terminal::{
    self, Frame, Key, Terminal, BAD, BG, DEPTH, GOLD, INK, LIME, MINT, PANEL, QUIET, SEA, TEAL,
    TEXT, WELL, WHITE,
};
use std::fs;
use std::io::{self, IsTerminal};
use std::os::unix::fs::MetadataExt;
use std::path::Path;

#[path = "package_screen.rs"]
mod screen;

// tools/user_pool.py INITIAL. nit independently enforces the image minimum.
const BASE: [&str; 2] = ["hello", "ripgrep"];

#[derive(Debug, PartialEq, Eq)]
struct Package {
    name: String,
    active: bool,
    draft: Option<bool>,
    wanted: bool,
}

impl Package {
    fn fixed(&self) -> bool {
        BASE.contains(&self.name.as_str())
    }

    fn changed(&self) -> bool {
        self.wanted != self.draft.unwrap_or(false)
    }

    fn role(&self) -> &'static str {
        match self.draft {
            Some(true) => "required",
            Some(false) => "optional",
            None => "absent",
        }
    }
}

fn catalog(text: &str, roles: &Roles) -> io::Result<Vec<Package>> {
    let bad = || io::Error::other("unexpected local package catalogue");
    let mut items: Vec<Package> = Vec::new();
    if !text.ends_with('\n') || text.contains('\r') {
        return Err(bad());
    }
    for line in text.split_terminator('\n') {
        let (name, state) = line.split_once('\t').ok_or_else(bad)?;
        if !(1..=128).contains(&name.len())
            || !name.as_bytes()[0].is_ascii_alphanumeric()
            || !name
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
            || items.len() >= 128
            || items.last().is_some_and(|p| p.name.as_str() >= name)
        {
            return Err(bad());
        }
        let active = match state {
            "installed" => true,
            "available" => false,
            _ => return Err(bad()),
        };
        let draft = roles.get(name).copied();
        items.push(Package {
            name: name.into(),
            active,
            draft,
            wanted: draft.unwrap_or(false),
        });
    }
    for name in BASE {
        require(
            items.iter().any(|p| p.name == name && p.active),
            "missing active base package",
        )?;
    }
    Ok(items)
}

fn available() -> io::Result<String> {
    command_output("/bin/nit", &["available"], false)
}

fn verify(base: &Baseline, before: &str) -> io::Result<()> {
    require(
        before == available()?,
        "local package selection changed, try again",
    )?;
    base.verify()
}

// Rebuild from the immutable snapshot on every review. Dropping this Draft
// discards both Nith edits together if either edit or either planner fails.
fn candidate(base: &Baseline, roles: &Roles, items: &[Package]) -> io::Result<Vec<u8>> {
    let proposed = Draft::create(Path::new("/tmp"))?;
    for name in [ENTRY, "catalog.lock"] {
        fs::write(proposed.0.join(name), bytes(&base.snapshot.0.join(name))?)?;
    }
    let change = difference(
        roles.clone(),
        items.iter().map(|p| (p.name.as_str(), p.wanted)),
    );
    require(
        BASE.iter().all(|&k| change.after.get(k) == Some(&true)),
        "base packages required",
    )?;
    let file = proposed.path(ENTRY);
    rewrite(&file, &change, false)?;
    context::compile_output(&proposed, false)?;
    proposed.plan_output(false)?;
    proposed.check_catalog()?;
    bytes(Path::new(&file))
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Notice {
    None,
    Locked,
    Rejected,
    Unchanged,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Event {
    Stay,
    Cancel,
    Validate,
    Back,
    Save,
}

struct Picker {
    items: Vec<Package>,
    query: String,
    cursor: usize,
    review: bool,
    notice: Notice,
    ru: bool,
    plain: bool,
}

impl Picker {
    fn new(items: Vec<Package>, ru: bool, plain: bool) -> Self {
        Self {
            items,
            query: String::new(),
            cursor: 0,
            review: false,
            notice: Notice::None,
            ru: ru && !plain,
            plain,
        }
    }

    fn t<'a>(&self, ru: &'a str, en: &'a str) -> &'a str {
        if self.ru {
            ru
        } else {
            en
        }
    }

    fn visible(&self) -> Vec<usize> {
        self.items
            .iter()
            .enumerate()
            .filter(|(_, p)| {
                if self.review {
                    p.changed()
                } else {
                    self.query.is_empty() || p.name.to_ascii_lowercase().contains(&self.query)
                }
            })
            .map(|(i, _)| i)
            .collect()
    }

    fn count(&self) -> usize {
        self.items.iter().filter(|p| p.changed()).count()
    }

    fn key(&mut self, key: Key, rows: usize) -> Event {
        let visible = self.visible();
        let end = visible.len().saturating_sub(1);
        self.notice = Notice::None;
        match key {
            Key::Escape => return Event::Cancel,
            Key::Tab if !self.plain => self.ru = !self.ru,
            Key::Up => self.cursor = self.cursor.saturating_sub(1),
            Key::Down => self.cursor = (self.cursor + 1).min(end),
            Key::Home => self.cursor = 0,
            Key::End => self.cursor = end,
            Key::PgUp => self.cursor = self.cursor.saturating_sub(rows),
            Key::PgDn => self.cursor = (self.cursor + rows).min(end),
            Key::Left | Key::Backspace if self.review => {
                self.review = false;
                self.cursor = 0;
                return Event::Back;
            }
            Key::Next if self.review => return Event::Save,
            _ if self.review => {}
            Key::Enter if self.count() > 0 => return Event::Validate,
            Key::Enter => self.notice = Notice::Unchanged,
            Key::Byte(b' ') => {
                if let Some(&i) = visible.get(self.cursor) {
                    let p = &mut self.items[i];
                    if p.fixed() && p.wanted {
                        self.notice = Notice::Locked;
                    } else {
                        p.wanted = !p.wanted;
                    }
                }
            }
            Key::Clear => {
                self.query.clear();
                self.cursor = 0;
            }
            Key::Backspace => {
                self.query.pop();
                self.cursor = 0;
            }
            Key::Byte(b)
                if self.query.len() < 128
                    && (b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-')) =>
            {
                self.query.push(char::from(b.to_ascii_lowercase()));
                self.cursor = 0;
            }
            _ => {}
        }
        Event::Stay
    }
}

fn console() -> io::Result<(bool, bool)> {
    require(
        io::stdin().is_terminal() && io::stdout().is_terminal(),
        "need an interactive terminal, use nixith packages --list",
    )?;
    let device = fs::metadata("/proc/self/fd/0")?.rdev();
    require(
        device == fs::metadata("/proc/self/fd/1")?.rdev(),
        "use the same terminal for input and output",
    )?;
    // Only the installed Linux VT gets palette escapes. Foot and serial
    // sessions use the terminal's own glyphs and an alternate screen.
    let vt = device == (4 << 8) + 1;
    let plain = vt
        && (Path::new("/run/nx-ascii").exists() || !Path::new("/etc/nixith/setup.psf").is_file());
    Ok((vt, plain))
}

fn interact(
    ui: &mut Picker,
    vt: bool,
    base: &Baseline,
    roles: &Roles,
    pool: &str,
) -> io::Result<Option<Vec<u8>>> {
    let mut term = Terminal::open(vt, ui.plain)?;
    let mut ready = None;
    'redraw: loop {
        let mut frame = term.frame();
        let rows = ui.paint(&mut frame);
        term.show(frame)?;
        while !terminal::pending(300)? {
            if term.dimensions_changed() {
                term.invalidate();
                continue 'redraw;
            }
        }
        let key = terminal::key()?;
        if term.dimensions_changed() {
            term.invalidate();
            continue;
        }
        if rows == 0 && key != Key::Escape {
            continue;
        }
        match ui.key(key, rows) {
            Event::Stay => {}
            Event::Back => ready = None,
            Event::Cancel => return Ok(None),
            Event::Validate => {
                verify(base, pool)?;
                match candidate(base, roles, &ui.items) {
                    Ok(bytes) => {
                        ui.review = true;
                        ui.cursor = 0;
                        ready = Some(bytes);
                    }
                    Err(_) => ui.notice = Notice::Rejected,
                }
                terminal::flush_keys()?;
            }
            Event::Save => {
                let draft = ready
                    .take()
                    .ok_or_else(|| io::Error::other("missing checked draft"))?;
                return Ok(Some(draft));
            }
        }
    }
}

pub(crate) fn choose_packages(record: journal::Journal, list: bool) -> io::Result<()> {
    let terminal = if list { None } else { Some(console()?) };
    let base = Baseline::read(record)?;
    let roles = role_table(&base.snapshot.path(ENTRY), false)?;
    let pool = available()?;
    let items = catalog(&pool, &roles)?;
    let Some((vt, plain)) = terminal else {
        base.verify()?;
        reportln!("package\tactive\tdraft\tbase");
        for p in items {
            let yes = |flag| if flag { "yes" } else { "no" };
            reportln!(
                "{}\t{}\t{}\t{}",
                p.name,
                yes(p.active),
                p.role(),
                yes(p.fixed())
            );
        }
        return Ok(());
    };
    let ru = fs::read_to_string("/run/nixith-settings/language").is_ok_and(|s| s.trim() == "ru");
    let mut ui = Picker::new(items, ru, plain);
    let Some(proposed) = interact(&mut ui, vt, &base, &roles, &pool)? else {
        reportln!(
            "{}",
            ui.t("Отмена. Файл не изменён.", "Cancelled. Draft unchanged.")
        );
        return Ok(());
    };
    let original = bytes(&base.snapshot.0.join(ENTRY))?;
    verify(&base, &pool)?;
    source::replace(&Path::new(PROJECT).join(ENTRY), &original, &proposed)?;
    reportln!(
        "{}",
        ui.t(
            "Сохранён ~/profile.nith. Активный профиль прежний.",
            "Saved ~/profile.nith. Active session unchanged."
        )
    );
    for p in ui.items.iter().filter(|p| p.changed()) {
        reportln!("  {} {}", if p.wanted { "+" } else { "-" }, p.name);
    }
    reportln!(
        "{}",
        ui.t(
            "Проверить весь черновик: nixith plan    Применить: nixith apply",
            "Review the full draft with nixith plan. Activate with nixith apply."
        )
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::super::roles;
    use super::*;

    const POOL: &str =
        "fd\tavailable\nhello\tinstalled\njq\tinstalled\nripgrep\tinstalled\ntree\tavailable\n";

    fn draft() -> Roles {
        roles("hello\trequired\nripgrep\trequired\nfd\trequired\njq\toptional\ncustom\toptional\n")
            .unwrap()
    }
    fn ui() -> Picker {
        Picker::new(catalog(POOL, &draft()).unwrap(), false, false)
    }
    fn text(ui: &Picker, w: usize, h: usize) -> String {
        let mut f = Frame::new(w, h, ui.plain);
        ui.paint(&mut f);
        f.lines().join("\n")
    }

    #[test]
    fn typed_catalogue_is_sorted_complete_and_bounded() {
        let p = ui();
        assert_eq!(p.count(), 0);
        assert!(p.items[0].wanted && !p.items[0].active);
        assert!(p.items[2].active && !p.items[2].wanted);
        assert_eq!(p.items[4].role(), "absent");
        for bad in [
            "",
            "hello\tinstalled\n",
            POOL.trim_end(),
            "fd",
            "hello\tbad\n",
        ] {
            assert!(catalog(bad, &draft()).is_err());
        }
        for row in [
            "-key",
            "0\nx",
            "0\tx",
            "0\x1b[32m",
            "0é",
            "fd",
            "tree",
            &"1".repeat(129),
        ] {
            assert!(
                catalog(&format!("{row}\tavailable\n{POOL}"), &draft()).is_err(),
                "{row:?}"
            );
        }
        for invalid in [
            POOL.replace("fd\tavailable", "fd\tunknown"),
            POOL.replace("hello\tinstalled", "hello\tavailable"),
            POOL.replace("\n", "\r\n"),
            format!("{POOL}\n"),
        ] {
            assert!(catalog(&invalid, &draft()).is_err());
        }
        let names = |n: usize| {
            (0..n)
                .map(|i| format!("0{i:03}\tavailable\n"))
                .collect::<String>()
                + POOL
        };
        assert_eq!(catalog(&names(123), &draft()).unwrap().len(), 128);
        assert!(catalog(&names(124), &draft()).is_err());
    }

    #[test]
    fn choosing_explicit_deltas_keeps_other_roles_and_absences() {
        let mut p = ui();
        p.key(Key::Byte(b' '), 4);
        p.key(Key::Byte(b'J'), 4);
        assert_eq!(p.visible(), [2]);
        p.key(Key::Byte(b' '), 4);
        assert_eq!(p.count(), 2);
        let change = difference(draft(), p.items.iter().map(|p| (p.name.as_str(), p.wanted)));
        assert_eq!(change.add, ["jq"]);
        assert_eq!(change.remove, ["fd"]);
        assert!(!change.after.contains_key("tree"));
        assert!(!change.after["custom"]);
        assert_eq!(p.key(Key::Enter, 4), Event::Validate);
        p.review = true;
        assert_eq!(p.visible(), [0, 2]); // full change set even while filtered
        assert_eq!(p.key(Key::Enter, 4), Event::Stay);
        assert_eq!(p.key(Key::Byte(b' '), 4), Event::Stay);
        assert_eq!(p.key(Key::Next, 4), Event::Save);
        assert_eq!(p.key(Key::Escape, 4), Event::Cancel);
        assert_eq!(p.key(Key::Left, 4), Event::Back);
        assert_eq!(p.visible(), [2]);
        assert_eq!(p.key(Key::Next, 4), Event::Stay);
        assert_eq!(p.key(Key::Escape, 4), Event::Cancel);
    }

    #[test]
    fn floor_empty_filter_and_navigation_cannot_save() {
        let mut p = ui();
        assert_eq!(p.key(Key::Enter, 3), Event::Stay);
        assert_eq!(p.notice, Notice::Unchanged);
        for letter in [b'h', b'r'] {
            p.key(Key::Byte(letter), 3);
            p.key(Key::Byte(b' '), 3);
            assert_eq!(p.notice, Notice::Locked);
            assert_eq!(p.count(), 0);
            p.key(Key::Clear, 3);
        }
        for key in [
            Key::End,
            Key::Up,
            Key::PgUp,
            Key::Home,
            Key::PgDn,
            Key::Down,
            Key::Down,
        ] {
            p.key(key, 3);
            assert!(p.cursor < p.items.len());
        }
        assert_eq!(p.cursor, 4);
        p.key(Key::Byte(b'z'), 3);
        assert!(p.visible().is_empty());
        p.key(Key::Byte(b' '), 3);
        assert_eq!(p.count(), 0);
        p.key(Key::Backspace, 3);
        assert_eq!(p.visible().len(), 5);
        assert_eq!(p.cursor, 0);
    }

    #[test]
    fn english_russian_plain_tiny_and_large_geometry() {
        let mut p = ui();
        for (w, h) in [(1, 1), (24, 10), (63, 100), (128, 17)] {
            let mut f = Frame::new(w, h, false);
            assert_eq!(p.paint(&mut f), 0);
        }
        for (w, h) in [
            (64, 18),
            (68, 21),
            (80, 24),
            (102, 22),
            (128, 48),
            (400, 160),
        ] {
            for ru in [true, false] {
                p.ru = ru;
                let first = text(&p, w, h);
                assert!(first.contains(p.t("Личные пакеты", "Personal packages")));
                assert!(
                    first.contains("ripgrep") && first.contains("Enter") && first.contains("Esc")
                );
                p.key(Key::Byte(b' '), 5);
                p.review = true;
                let second = text(&p, w, h);
                assert!(
                    second.contains("F10")
                        && second.contains("- fd")
                        && !second.contains("ripgrep")
                );
                p.key(Key::Left, 5);
                p.key(Key::Byte(b' '), 5);
            }
        }
        p.plain = true;
        p.key(Key::Tab, 5);
        assert!(text(&p, 80, 24).is_ascii());
        p.items[0].name = "a".repeat(126) + "-z";
        assert!(text(&p, 64, 18).contains("aaaaaa-z"));
    }
}
