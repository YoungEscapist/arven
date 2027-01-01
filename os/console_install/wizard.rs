//! Keyboard-only, offline setup. The entry points for the real installer and
//! the terminal tour supply separate disk backends. Only a verified target
//! with a freshly entered confirmation can reach install_ready.
use crate::choices::{valid_display, valid_user, Settings};
use crate::defaults::{self, keyboards, locales, valid_host, PERSONAL_EXTRAS};
use crate::design::{self, footer, info, page, row, Area, Theme};
use crate::device::Disk;
#[cfg(workstation)]
use crate::secret;
use crate::secret::Password;
use crate::terminal::*;
use std::io;
use std::time::Duration;

#[derive(Clone, Copy)]
pub struct Edition {
    pub serial: bool,
    pub ascii: bool,
    pub uutils: bool,
    pub template: bool,
    pub preview: bool,
    pub kernshuffle: bool,
}

pub struct Auth {
    pub login: String,
    #[cfg(workstation)]
    pub pass: Password,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Field {
    Language,
    Zone,
    Keyboard,
    Locale,
    User,
    Host,
    Display,
    Desktop,
    Network,
    Utilities,
    Template,
    Package(u8),
    Next,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Move {
    Back,
    Forward,
    Exit,
    Choose,
}

enum DriveChoice {
    Check(Disk),
    Back,
    Exit,
}

const DESKTOPS: [&str; 3] = ["auto", "iwc", "console"];
const PACKAGE_COUNT: usize = if cfg!(workstation) {
    PERSONAL_EXTRAS.len()
} else {
    3
};
const PACKAGE_HELP: [(&str, &str); PERSONAL_EXTRAS.len()] = [
    (
        "Фильтры и форматирование JSON в терминале.",
        "Filter and format JSON in the terminal.",
    ),
    (
        "Поиск файлов по имени, пути и расширению.",
        "Find files by name, path or extension.",
    ),
    (
        "Вывод структуры каталогов в виде дерева.",
        "Show a directory tree in the terminal.",
    ),
    (
        "Определение типа файла по его содержимому.",
        "Identify a file's type based on its contents.",
    ),
    (
        "Интерактивный нечёткий поиск по спискам.",
        "Interactively search lists using fuzzy matching.",
    ),
    (
        "Измерение и сравнение времени выполнения команд.",
        "Benchmark and compare command runtimes.",
    ),
    (
        "Текстовый редактор для терминала.",
        "Edit text files in the terminal.",
    ),
    (
        "Поиск исполняемого файла команды в PATH.",
        "Find a command's executable in PATH.",
    ),
];

fn cycle(value: &mut String, choices: &[&str], back: bool) {
    let pos = choices.iter().position(|v| *v == value).unwrap_or(0);
    let next = if back {
        pos + choices.len() - 1
    } else {
        pos + 1
    };
    *value = choices[next % choices.len()].to_owned();
}

fn move_selection(current: &mut usize, count: usize, k: Key) -> bool {
    use Key::*;
    if count == 0 {
        *current = 0;
        return false;
    }
    *current = match k {
        Up => (*current + count - 1) % count,
        Down => (*current + 1) % count,
        Home => 0,
        End => count - 1,
        PgUp => current.saturating_sub(6),
        PgDn => (*current + 6).min(count - 1),
        _ => return false,
    };
    true
}

fn fields(page: usize, edition: Edition) -> Vec<Field> {
    use Field::*;
    let mut list = match page {
        0 => vec![Language, Zone],
        1 => vec![User, Host, Display],
        2 => vec![],
        _ => unreachable!(),
    };
    if page == 0 && cfg!(workstation) {
        list.push(Keyboard);
    }
    if page == 0 {
        list.push(Locale);
    }
    if page == 1 && cfg!(workstation) {
        list.extend([Desktop, Network]);
        if edition.uutils {
            list.push(Utilities);
        }
    }
    if page == 2 {
        if edition.template {
            list.push(Template);
        }
        list.extend((0..PACKAGE_COUNT as u8).map(Package));
    }
    list.push(Next);
    list
}

pub(crate) fn view_port(selected: usize, count: usize, visible: usize) -> usize {
    selected
        .saturating_sub(visible / 2)
        .min(count.saturating_sub(visible))
}

// A failed refresh or a replaced drive must not silently arm another row.
// Only a fresh visit or an explicit F5 starts without a prior identity.
fn drive_list<T: PartialEq>(
    result: io::Result<Vec<T>>,
    previous: Option<&T>,
    problem: &mut String,
    t: Theme,
) -> (Vec<T>, usize) {
    let Ok(drives) = result else {
        *problem = t
            .t(
                "Не удалось получить список дисков. Нажмите F5.",
                "Cannot read drive list. Press F5 to retry.",
            )
            .into();
        return (Vec::new(), 0);
    };
    let Some(previous) = previous else {
        return (drives, 0);
    };
    if let Some(at) = drives.iter().position(|disk| disk == previous) {
        return (drives, at);
    }
    *problem = t
        .t(
            "Диск изменился. Нажмите F5 и выберите диск заново.",
            "Drive changed. Press F5 and select a drive again.",
        )
        .into();
    (Vec::new(), 0)
}

pub struct Wizard {
    term: Terminal,
    pub theme: Theme,
    edition: Edition,
    settings: Settings,
    shell: Option<&'static str>,
    zones: Vec<String>,
}

fn apply_defaults(
    settings: &mut Settings,
    text: &str,
    zones: &[String],
    ascii: bool,
    has_uutils: bool,
) -> io::Result<Option<&'static str>> {
    let defaults = defaults::parse(text, zones)?;
    // The builder selected the shell binary. This label is independent
    // of the editable utilities selection and never becomes a command.
    let mut shell = None;
    if defaults.setup.get("utilities") == Some(&"uutils") && !has_uutils {
        return Err(io::Error::other("uutils is absent from this image"));
    }
    let extras = defaults
        .setup
        .get("personal")
        .and_then(|value| defaults::personal_mask(value));
    if !cfg!(workstation) && extras.is_some_and(|mask| mask > 7) {
        return Err(io::Error::other("packages are absent from this edition"));
    }
    settings.host = defaults.host.into();
    settings.desktop = defaults.desktop.into();
    for (name, value) in defaults.setup {
        match name {
            "language" => settings.language = if ascii { "en" } else { value }.into(),
            "locale" => settings.locale = value.into(),
            "timezone" => settings.zone = value.into(),
            "keyboard" => settings.keyboard = value.into(),
            "network" => {
                settings.network = value == "dhcp";
                settings.ipv4 = defaults::static_address(value).unwrap_or_default().into();
            }
            "utilities" => settings.utilities = value == "uutils",
            "shell" => {
                shell = Some(if value == "brush" {
                    "Brush"
                } else {
                    "BusyBox ash"
                })
            }
            "personal" => {
                settings.extras = extras.expect("validated personal defaults");
                // Even an empty selection overrides the optional ISO profile.
                settings.draft = false;
            }
            _ => unreachable!(),
        }
    }
    Ok(shell)
}

impl Wizard {
    pub fn new(edition: Edition, zones: Vec<String>, defaults: Option<&str>) -> io::Result<Self> {
        if !zones.iter().any(|z| z == "UTC") {
            return Err(io::Error::other("missing UTC time zone"));
        }
        let mut theme = Theme {
            ru: !edition.ascii,
            workstation: cfg!(workstation),
            preview: edition.preview,
        };
        let mut settings = Settings {
            language: theme.t("ru", "en").into(),
            utilities: edition.uutils,
            draft: edition.template,
            network: theme.workstation,
            keyboard: if theme.workstation {
                "us,ru".into()
            } else {
                "us".into()
            },
            desktop: if theme.workstation {
                "auto".into()
            } else {
                "console".into()
            },
            ..Default::default()
        };
        let mut shell = None;
        if let Some(text) = defaults {
            if !theme.workstation {
                return Err(io::Error::other("unexpected Workstation defaults"));
            }
            shell = apply_defaults(&mut settings, text, &zones, edition.ascii, edition.uutils)?;
            theme.ru = settings.language == "ru";
        }
        Ok(Self {
            term: Terminal::open(!edition.serial, edition.ascii)?,
            theme,
            edition,
            settings,
            shell,
            zones,
        })
    }

    fn toggle(&mut self) {
        if !self.edition.ascii {
            self.theme.ru = !self.theme.ru;
            self.settings.language = self.theme.t("ru", "en").into();
        }
    }

    fn event(&mut self, mut paint: impl FnMut(&mut Frame)) -> io::Result<Key> {
        loop {
            let mut f = self.term.frame();
            let tiny = design::small(&mut f);
            if !tiny {
                paint(&mut f);
            }
            self.term.show(f)?;
            while !pending(400)? {
                if self.term.dimensions_changed() {
                    break;
                }
            }
            if self.term.dimensions_changed() {
                self.term.invalidate();
                continue;
            }
            let pressed = key()?;
            if !tiny {
                return Ok(pressed);
            }
            if pressed == Key::Escape {
                return Err(io::Error::other("terminal too small"));
            }
        }
    }

    fn status(&mut self, paint: impl FnOnce(&mut Frame)) -> io::Result<()> {
        let mut f = self.term.frame();
        if !design::small(&mut f) {
            paint(&mut f);
        }
        self.term.show(f)
    }

    fn help(&mut self, step: usize) -> io::Result<()> {
        use Key::*;
        let mut section = 0;
        loop {
            let t = self.theme;
            let chapters=[
                (t.t("Подготовка","Before you start"),t.t("Нужна отдельная ВМ с UEFI и пустым диском от 512 МиБ. Система проверит каждый байт. Установка рядом с другой ОС недоступна.",
                    "Use a separate UEFI VM and an empty drive of at least 512 MiB. Every byte is checked. Dual boot is unavailable.")),
                (t.t("Клавиатура","Keyboard"),t.t("Стрелки выбирают пункт и меняют значение. Enter открывает поле. F10 переходит к следующему этапу. Esc возвращает назад. Ctrl+U очищает ввод.",
                    "Arrows select rows and change values. Enter opens a field. F10 advances one step. Esc returns to the previous screen. Ctrl+U clears input.")),
                (t.t("Диски и доступ","Storage and access"),if t.workstation {t.t("Введите разные пароли для входа и LUKS2. При загрузке сначала разблокируйте диск. Раздел EFI открыт. Запасного ключа для восстановления нет.",
                    "Use separate login and LUKS2 passwords. Unlock the disk first at boot. EFI is unencrypted. There is no recovery key.")} else {t.t("В этой редакции данные находятся на незашифрованном разделе ext4. Для входа задайте пароль. Не храните личные файлы в тестовой ВМ.",
                    "This edition stores data on an unencrypted ext4 partition. Set a login password. Keep personal files out of the test VM.")}),
                (t.t("Первый запуск","First boot"),t.t("План программ из Rune можно изучить и применить после входа. Для сохранения файлов в именованной ВМ выполните off и дождитесь завершения.",
                    "Review the Rune package plan after signing in. To save files in a named VM use off and wait for shutdown.")),
            ];
            let k = self.event(|f| {
                let a = page(f, t, step, t.t("Справка", "Installation guide"));
                let split = a.w > 85;
                let x = if split { a.x + 30 } else { a.x };
                let y = if split { a.y + 1 } else { a.y + 8 };
                let w = if split { a.w - 30 } else { a.w };
                for (i, (name, _)) in chapters.iter().enumerate() {
                    let at = a.y + 2 * i;
                    let (fg, bg) = if i == section {
                        (BG, MINT)
                    } else {
                        (TEXT, PANEL)
                    };
                    let ww = if split { 27 } else { a.w };
                    f.bar(a.x, at, ww, bg);
                    f.text(a.x + 2, at, &format!("0{}  {}", i + 1, name), fg, bg);
                }
                info(
                    f,
                    Area {
                        x,
                        y,
                        w,
                        h: if split { 8 } else { a.h - 8 },
                    },
                    chapters[section].0,
                    chapters[section].1,
                    TEAL,
                );
                footer(
                    f,
                    t,
                    Area::screen(f),
                    &[
                        ("↑↓", t.t("Раздел", "Chapter")),
                        ("Esc", t.t("Закрыть", "Close")),
                        ("Tab", "RU / EN"),
                    ],
                    "",
                );
            })?;
            if move_selection(&mut section, chapters.len(), k) {
                continue;
            }
            match k {
                Escape | Help | Enter => return Ok(()),
                Tab => self.toggle(),
                _ => (),
            }
        }
    }

    // The overview has no handle to the drive selection or the write path.
    fn inventory(&mut self) -> io::Result<()> {
        use Key::*;
        let mut snapshot = crate::device::inventory();
        let mut scan = 1u32;
        let mut at = 0;
        loop {
            let t = self.theme;
            let rows = snapshot.as_deref().ok();
            let count = rows.map_or(0, <[_]>::len);
            let k = self.event(|f| crate::inventory::draw(f, t, rows, at, scan))?;
            if move_selection(&mut at, count, k) {
                continue;
            }
            match k {
                Escape | Inventory | Enter => return Ok(()),
                Tab => self.toggle(),
                Rescan => {
                    snapshot = crate::device::inventory();
                    scan = scan.saturating_add(1);
                    at = 0;
                }
                _ => (),
            }
        }
    }

    fn start(&mut self) -> io::Result<Move> {
        use Key::*;
        let mut at = 0;
        loop {
            let t = self.theme;
            let k = self.event(|f| design::welcome(f, t, at))?;
            if move_selection(&mut at, 3, k) {
                continue;
            }
            match k {
                Tab | Left | Right => self.toggle(),
                Enter if at == 0 => return Ok(Move::Forward),
                Help => self.help(0)?,
                Inventory => self.inventory()?,
                Enter if at == 1 => self.help(0)?,
                Enter if at == 2 => return Ok(Move::Exit),
                Escape if at == 2 => at = 0,
                Escape | Byte(b'q') => at = 2,
                _ => (),
            }
        }
    }

    fn caption(&self, field: Field) -> (&'static str, String, &'static str) {
        use Field::*;
        let t = self.theme;
        let s = &self.settings;
        let switch = |on| {
            if on {
                t.t("Вкл", "On")
            } else {
                t.t("Выкл", "Off")
            }
        };
        match field {
            Language=>(t.t("Язык установщика","Installer language"),t.t("Русский","English").into(),
                t.t("Tab переключает язык мастера. Для приложений выберите системную локаль ниже.",
                    "Use Tab to change the setup language. Set the locale for installed applications below.")),
            Zone=>(t.t("Часовой пояс","Time zone"),s.zone.clone(),
                t.t("Нажмите Enter и введите город латиницей. Часовой пояс используется системными часами и панелью IWC.",
                    "Press Enter and type a city to filter the list. Applies to the local clock and IWC panel.")),
            Keyboard=>(t.t("Раскладка IWC","IWC keyboard"),s.keyboard.to_uppercase().replace(','," + "),
                t.t("Переключение в IWC по Ctrl+Space или Alt+Shift. При установке, вводе паролей и в системной консоли используется US.",
                    "Switch with Ctrl+Space or Alt+Shift in IWC. Setup, passwords and the system console use US.")),
            Locale => (t.t("Локаль системы", "System locale"), s.locale.clone(),
                t.t("Enter открывает список. Локаль задаёт формат дат и чисел для программ, которые её поддерживают.",
                    "Press Enter to choose the date and number format for applications with locale support.")),
            Display => (t.t("Полное имя", "Full name"), if s.display.is_empty() {t.t("Не задано", "Optional").into()} else {s.display.clone()},
                t.t("Необязательно, до 48 знаков. F2 переключает US и RU для этого поля. Вход по имени пользователя.",
                    "Optional, up to 48 characters. F2 switches US and RU input for this field. Use the user name to sign in.")),
            User=>(t.t("Пользователь","User name"),s.user.clone(),
                t.t("Личная учётная запись с UID 1000. Начните со строчной латинской буквы. Затем можно вводить цифры, дефис и подчёркивание.",
                    "Local account with UID 1000. Start with a lowercase ASCII letter, then use lowercase letters, digits, hyphens or underscores.")),
            Host=>(t.t("Имя компьютера","Host name"),s.host.clone(),
                t.t("Одна метка до 63 символов. Подойдут латинские буквы и цифры, между ними можно ставить дефисы.",
                    "One host label up to 63 characters. Use ASCII letters and digits, with hyphens between them.")),
            Desktop=>(t.t("После входа","After login"),desktop(t,&s.desktop).into(),
                t.t("Авто учитывает флаг --desktop. IWC открывает рабочий стол. Из консоли его можно запустить командой desktop. F12 возвращает в консоль.",
                    "Auto follows --desktop. IWC opens the desktop. Use desktop at the console to start it manually. F12 returns to the console.")),
            Network=>(t.t("Ethernet","Ethernet"),network_label(t, s).into(),
                t.t("Стрелки меняют режим. DHCPv4 и статический IP включаются после входа. Для ручного подключения служит net up. Установка идёт без сети.",
                    "Arrows change mode. DHCPv4 and static IP connect after login. In manual mode use net up. Installation stays offline.")),
            Utilities=>(t.t("Утилиты оболочки","Shell utilities"),if s.utilities{"uutils".into()}else{"BusyBox".into()},
                t.t("Выберите команды для интерактивной оболочки. Загрузка и восстановление всегда используют BusyBox.",
                    "Select commands for your interactive shell. Startup and recovery always use BusyBox.")),
            Template=>(t.t("Профиль из ISO","ISO profile"),switch(s.draft).into(),
                t.t("Образ содержит готовый профиль Rune. Выбор отдельных пакетов заменяет шаблон. Перед применением вы увидите план при первом входе.",
                    "The image includes a Rune profile. Choosing packages replaces this template. Review the plan before applying at first login.")),
            Package(n)=>{
                let on=s.extras&(1<<n)!=0;
                let bit = n as usize;
                let (ru, en) = PACKAGE_HELP[bit];
                (PERSONAL_EXTRAS[bit], if on {"[+]".into()} else {"[ ]".into()}, t.t(ru, en))
            }
            Next=>(t.t("Далее","Continue"),"→".into(),
                t.t("Можно вернуться и изменить настройки до подтверждения установки.","You can go back and change these choices until the final confirmation.")),
        }
    }

    fn edit_name(&mut self, field: Field) -> io::Result<()> {
        use Key::*;
        let (source, limit) = match field {
            Field::User => (&self.settings.user, 32),
            Field::Host => (&self.settings.host, 63),
            Field::Display => (&self.settings.display, 48),
            _ => unreachable!(),
        };
        let mut input = source.clone();
        let mut selected = !input.is_empty();
        let mut invalid = false;
        let mut ru_input = false;
        let mut utf8 = Vec::new();
        loop {
            let t = self.theme;
            let (title, _, hint) = self.caption(field);
            let k = self.event(|f| {
                let a = page(f, t, 1, title);
                let label = match field {
                    Field::User => t.t("Учётная запись", "Local account"),
                    Field::Host => t.t("Сетевое имя", "Host name"),
                    _ => t.t("Имя в учётной записи", "Account display name"),
                };
                f.text(a.x, a.y, label, TEXT, BG);
                f.end(
                    a.right(),
                    a.y,
                    &format!("{} / {}", len(&input), limit),
                    QUIET,
                    BG,
                );
                edit_box(f, a, a.y + 3, &input, selected);
                if invalid {
                    f.text(
                        a.x,
                        a.y + 6,
                        t.t(
                            "Проверьте имя и допустимые символы.",
                            "Check the name and allowed characters.",
                        ),
                        BAD,
                        BG,
                    );
                }
                info(
                    f,
                    Area {
                        x: a.x,
                        y: a.y + 8,
                        w: a.w,
                        h: 5,
                    },
                    t.t("Правила", "Rules"),
                    hint,
                    TEAL,
                );
                let mut actions = vec![
                    ("Enter", t.t("Сохранить", "Save")),
                    ("Ctrl+U", t.t("Очистить", "Clear")),
                    ("Esc", t.t("Назад", "Back")),
                ];
                if field == Field::Display {
                    actions.push(("F2", "US/RU"));
                }
                footer(
                    f,
                    t,
                    Area::screen(f),
                    &actions,
                    if ru_input { "RU" } else { "US" },
                );
            })?;
            invalid = false;
            if !matches!(k, Byte(128..=255)) {
                utf8.clear()
            }
            match k {
                Escape => return Ok(()),
                Tab => self.toggle(),
                Layout if field == Field::Display => ru_input = !ru_input,
                Clear => {
                    selected = false;
                    input.clear();
                }
                Backspace | Delete => {
                    if selected {
                        input.clear();
                    } else {
                        input.pop();
                    }
                    selected = false;
                }
                Left | Right | End => selected = false,
                Enter => {
                    match field {
                        Field::User if valid_user(&input) => self.settings.user = input,
                        Field::Host if valid_host(&input) => self.settings.host = input,
                        Field::Display if valid_display(&input) => self.settings.display = input,
                        _ => {
                            invalid = true;
                            continue;
                        }
                    }
                    return Ok(());
                }
                Byte(c) => {
                    let letter = if c.is_ascii() {
                        if ru_input {
                            russian(c as char)
                        } else {
                            c as char
                        }
                    } else if field == Field::Display {
                        utf8.push(c);
                        match std::str::from_utf8(&utf8) {
                            Ok(text) => {
                                let letter = text.chars().next().unwrap();
                                utf8.clear();
                                if !matches!(letter, 'А'..='я' | 'ё' | 'Ё') {
                                    invalid = true;
                                    continue;
                                }
                                letter
                            }
                            Err(e) if e.error_len().is_none() && utf8.len() < 4 => continue,
                            _ => {
                                utf8.clear();
                                invalid = true;
                                continue;
                            }
                        }
                    } else {
                        invalid = true;
                        continue;
                    };
                    if selected {
                        input.clear();
                        selected = false;
                    }
                    if len(&input) < limit {
                        input.push(letter)
                    } else {
                        invalid = true;
                    }
                }
                _ => (),
            }
        }
    }

    fn picker(&mut self, field: Field) -> io::Result<()> {
        use Key::*;
        let (items, selected): (Vec<String>, &str) = match field {
            Field::Zone => (self.zones.clone(), &self.settings.zone),
            Field::Locale => (locales().map(String::from).collect(), &self.settings.locale),
            Field::Keyboard => (
                keyboards().map(String::from).collect(),
                &self.settings.keyboard,
            ),
            _ => unreachable!(),
        };
        let mut search = String::new();
        let mut at = items.iter().position(|s| s == selected).unwrap_or(0);
        loop {
            let t = self.theme;
            let (title, hint) = match field {
                Field::Zone => (
                    t.t("Выберите часовой пояс", "Choose a time zone"),
                    t.t("Поиск по городу", "Search by city"),
                ),
                Field::Locale => (
                    t.t("Выберите локаль", "Choose a locale"),
                    t.t("Поиск по коду локали", "Search by locale code"),
                ),
                _ => (
                    t.t("Раскладка IWC", "IWC keyboard"),
                    t.t("Поиск по коду раскладки", "Search by keyboard code"),
                ),
            };
            let query = search.to_ascii_lowercase();
            let hits: Vec<_> = items
                .iter()
                .filter(|s| s.to_ascii_lowercase().contains(&query))
                .collect();
            let k = self.event(|f| {
                let a = page(f, t, 0, title);
                f.text(a.x, a.y, hint, TEXT, BG);
                f.end(
                    a.right(),
                    a.y,
                    &format!(
                        "{} / {}",
                        if hits.is_empty() { 0 } else { at + 1 },
                        hits.len()
                    ),
                    TEAL,
                    BG,
                );
                edit_box(f, a, a.y + 3, &search, false);
                let n = a.h - 6;
                let start = view_port(at, hits.len(), n);
                if hits.is_empty() {
                    f.text(
                        a.x + 2,
                        a.y + 6,
                        t.t("Нет совпадений", "Nothing found"),
                        GOLD,
                        BG,
                    );
                }
                for (i, value) in hits.iter().enumerate().skip(start).take(n) {
                    let y = a.y + 6 + i - start;
                    let (fg, bg) = if i == at { (BG, MINT) } else { (INK, PANEL) };
                    f.bar(a.x, y, a.w, bg);
                    f.text(a.x + 3, y, value, fg, bg);
                    if field != Field::Zone {
                        f.fit(a.x + 22, y, a.w - 26, region_label(t, value), fg, bg);
                    }
                    if i == at {
                        f.end(a.right() - 3, y, "→", fg, bg);
                    }
                }
                footer(
                    f,
                    t,
                    Area::screen(f),
                    &[
                        ("↑↓", t.t("Список", "Browse")),
                        ("Enter", t.t("Выбрать", "Select")),
                        ("Esc", t.t("Назад", "Back")),
                    ],
                    "US",
                );
            })?;
            if move_selection(&mut at, hits.len(), k) {
                continue;
            }
            match k {
                Escape => return Ok(()),
                Tab => self.toggle(),
                Enter if !hits.is_empty() => {
                    let choice = hits[at].clone();
                    match field {
                        Field::Zone => self.settings.zone = choice,
                        Field::Locale => self.settings.locale = choice,
                        Field::Keyboard => self.settings.keyboard = choice,
                        _ => unreachable!(),
                    }
                    return Ok(());
                }
                Clear => {
                    search.clear();
                    at = 0
                }
                Backspace => {
                    search.pop();
                    at = 0
                }
                Byte(c) if (c.is_ascii_graphic() || c == b' ') && search.len() < 40 => {
                    search.push(if c == b' ' { '_' } else { c as char });
                    at = 0;
                }
                _ => (),
            }
        }
    }

    fn ethernet(&mut self, key: Key) -> io::Result<()> {
        use Key::*;
        let current = if !self.settings.ipv4.is_empty() {
            2
        } else if self.settings.network {
            0
        } else {
            1
        };
        let mut at = match key {
            Right => (current + 1) % 3,
            Left => (current + 2) % 3,
            _ => current,
        };
        if !matches!(key, Left | Right) {
            loop {
                let t = self.theme;
                let choices = [
                    (
                        "DHCPv4",
                        t.t(
                            "Получать адрес автоматически после входа.",
                            "Obtain an address automatically after login.",
                        ),
                    ),
                    (
                        t.t("Вручную", "Manual"),
                        t.t(
                            "Сеть выключена до команды net up.",
                            "Leave Ethernet down until you run net up.",
                        ),
                    ),
                    (
                        t.t("Статический IP", "Static IPv4"),
                        t.t(
                            "Задать свой адрес, шлюз и DNS.",
                            "Enter a fixed address, gateway and DNS.",
                        ),
                    ),
                ];
                let k = self.event(|f| {
                    let a = page(f, t, 1, "Ethernet");
                    f.text(
                        a.x,
                        a.y,
                        t.t(
                            "Настройка для установленной системы",
                            "For the installed system",
                        ),
                        TEAL,
                        BG,
                    );
                    let pad = a.h >= 21;
                    let step = if pad { 4 } else { 2 };
                    for (n, (title, _)) in choices.iter().enumerate() {
                        row(
                            f,
                            a,
                            a.y + step * (n + 1),
                            title,
                            if current == n {
                                t.t("Выбрано", "Current")
                            } else {
                                ""
                            },
                            n == at,
                            pad,
                            false,
                        );
                    }
                    let y = a.y + 4 * step;
                    info(
                        f,
                        Area {
                            x: a.x,
                            y,
                            w: a.w,
                            h: (a.bottom() - y).min(5),
                        },
                        choices[at].0,
                        choices[at].1,
                        TEAL,
                    );
                    footer(
                        f,
                        t,
                        Area::screen(f),
                        &[
                            ("↑↓", t.t("Режим", "Mode")),
                            ("Enter", t.t("Выбрать", "Select")),
                            ("Esc", t.t("Назад", "Back")),
                        ],
                        "",
                    );
                })?;
                if move_selection(&mut at, 3, k) {
                    continue;
                }
                match k {
                    Escape => return Ok(()),
                    Tab => self.toggle(),
                    Enter => break,
                    _ => (),
                }
            }
        }
        if at == 2 {
            if let Some(value) = self.fixed_address()? {
                self.settings.ipv4 = value;
                self.settings.network = false;
            }
        } else {
            self.settings.network = at == 0;
            self.settings.ipv4.clear();
        }
        Ok(())
    }

    fn fixed_address(&mut self) -> io::Result<Option<String>> {
        use Key::*;
        let mut fields = [String::new(), String::new(), String::new()];
        for (field, part) in fields.iter_mut().zip(self.settings.ipv4.split(' ')) {
            *field = part.into();
        }
        let mut at = 0;
        let mut selected = true;
        let mut invalid = false;
        loop {
            let t = self.theme;
            let k=self.event(|f|{
                let a=page(f,t,1,t.t("Статический IP", "Static IPv4"));
                let labels=[t.t("Адрес / префикс", "Address / prefix"),t.t("Шлюз","Gateway"),"DNS"];
                let hints=["10.0.2.15/24","10.0.2.2","10.0.2.3"];
                f.text(a.x,a.y,t.t("IPv4  /  Все три поля обязательны","IPv4  /  All three fields are required"),TEAL,BG);
                let pad=a.h>=21;
                let step=if pad{4}else{2};
                for n in 0..3 {
                    let y=a.y+step*(n+1);
                    let value = if n==at && !selected {format!("{}▌",fields[n])}
                           else if fields[n].is_empty() {"_".into()} else {fields[n].clone()};
                    row(f,a,y,labels[n],&value,at==n,pad,false);
                }
                let y=a.y+4*step;
                if invalid {
                    f.fit(a.x,y,a.w,t.t("Проверьте адрес, префикс, шлюз и DNS.","Check the address, prefix, gateway and DNS."),BAD,BG);
                }
                let example=format!("{}   {}",t.t("Пример","Example"),hints[at]);
                info(f,Area{x:a.x,y:y+1,w:a.w,h:(a.bottom()-y-1).min(5)},&example,
                    t.t("Префикс от 1 до 30. Укажите шлюз в той же подсети. Адреса применятся после входа.",
                        "Use a prefix from 1 to 30 and a gateway on the same subnet. Applied after login."),TEAL);
                footer(f,t,Area::screen(f),&[("↑↓",t.t("Поле","Field")),("Enter",if at==2{t.t("Сохранить","Save")}else{t.t("Далее","Next")}),("Esc",t.t("Назад","Back")),("Ctrl+U",t.t("Очистить","Clear"))],"US");
            })?;
            if move_selection(&mut at, 3, k) {
                selected = true;
                continue;
            }
            invalid = false;
            match k {
                Escape => return Ok(None),
                Tab => self.toggle(),
                Enter if at < 2 => {
                    at += 1;
                    selected = true;
                }
                Enter | Next => {
                    let value = fields.join(" ");
                    if crate::ipv4::valid(&value) {
                        return Ok(Some(value));
                    }
                    invalid = true;
                }
                Clear => {
                    fields[at].clear();
                    selected = false;
                }
                Backspace | Delete => {
                    if selected {
                        fields[at].clear()
                    } else {
                        fields[at].pop();
                    }
                    selected = false;
                }
                Byte(c) if c.is_ascii_digit() || c == b'.' || (at == 0 && c == b'/') => {
                    if selected {
                        fields[at].clear();
                        selected = false;
                    }
                    if fields[at].len() < if at == 0 { 18 } else { 15 } {
                        fields[at].push(c as char);
                    } else {
                        invalid = true;
                    }
                }
                _ => (),
            }
        }
    }

    fn configure(&mut self, step: usize, at: &mut usize) -> io::Result<Move> {
        use Field::*;
        let list = fields(step, self.edition);
        loop {
            let t = self.theme;
            let captions: Vec<_> = list.iter().map(|&field| self.caption(field)).collect();
            let field = list[*at];
            let message = if step == 2 {
                if self.settings.draft {
                    t.t(
                        "Профиль из образа. Пакеты ниже заменят его.",
                        "Image profile. Selecting a package replaces it.",
                    )
                } else {
                    t.t(
                        "В основе hello и ripgrep. Выбранные пакеты войдут в план Rune.",
                        "Base includes hello and ripgrep. Add packages to a Rune plan.",
                    )
                }
            } else if step == 1 {
                t.t(
                    "Личная учётная запись и первый сеанс",
                    "Local account and sign-in preferences",
                )
            } else {
                t.t(
                    "Для логина и паролей используется раскладка US.",
                    "User names and passwords always use US.",
                )
            };
            let k = self.event(|f| {
                let title = match step {
                    0 => t.t("Язык и время", "Language and time"),
                    1 => t.t("Параметры системы", "System preferences"),
                    _ => t.t("Программы и профиль Rune", "Software and Rune profile"),
                };
                let a = page(f, t, step, title);
                f.fit(a.x, a.y, a.w, message, TEXT, BG);
                let wide = a.w >= 90 && a.h >= 22;
                let rows = if wide {
                    Area {
                        w: a.w * 58 / 100,
                        ..a
                    }
                } else {
                    a
                };
                let budget = if wide { a.h - 2 } else { a.h - 6 };
                let stride = if budget >= list.len() * 4 {
                    4
                } else if budget >= list.len() * 2 {
                    2
                } else {
                    1
                };
                let pad = usize::from(stride == 4);
                let top = a.y + 2 + pad;
                let visible = (budget / stride).min(list.len());
                let first = view_port(*at, list.len(), visible);
                if visible < list.len() {
                    let count = format!("↑↓  {}-{} / {}", first + 1, first + visible, list.len());
                    f.end(rows.right(), a.y + 1, &count, TEAL, BG);
                }
                for (i, (name, value, _)) in captions.iter().enumerate().skip(first).take(visible) {
                    let action = list[i] == Next;
                    let gap = usize::from(action && stride == 1 && list.len() < budget);
                    let y = top + (i - first) * stride + gap;
                    row(f, rows, y, name, value, i == *at, pad == 1, action);
                }
                let tips = if wide {
                    let x = rows.right() + 3;
                    Area {
                        x,
                        y: a.y + 2,
                        w: a.right() - x,
                        h: if a.h >= 26 { 11 } else { 10 },
                    }
                } else {
                    Area {
                        x: a.x,
                        y: a.bottom() - 4,
                        w: a.w,
                        h: 4,
                    }
                };
                let (title, _, help) = &captions[*at];
                let info_title = if field == Next {
                    t.t("Перед записью", "Before writing")
                } else {
                    title
                };
                info(f, tips, info_title, help, TEAL);
                if wide && a.h >= 24 {
                    let x = tips.x + 3;
                    let y = tips.y + tips.h + 2;
                    f.text(x, y, t.t("В ОБРАЗЕ", "ON THIS IMAGE"), QUIET, BG);
                    f.text(x, y + 2, "Linux 7.4.0", INK, BG);
                    f.text(x, y + 3, "ninit  /  UEFI", TEXT, BG);
                    if t.workstation {
                        f.text(x, y + 4, "IWC  /  LUKS2", TEXT, BG);
                    }
                }
                let action = match field {
                    Field::Next => t.t("Далее", "Next"),
                    User | Host | Display | Zone | Keyboard | Locale | Network => {
                        t.t("Открыть", "Open")
                    }
                    _ => t.t("Изменить", "Change"),
                };
                footer(
                    f,
                    t,
                    Area::screen(f),
                    &[
                        ("↑↓", t.t("Поле", "Field")),
                        ("Enter", action),
                        ("F10", t.t("Далее", "Next")),
                        ("Esc", t.t("Назад", "Back")),
                        ("F1", t.t("Справка", "Help")),
                    ],
                    "",
                );
            })?;
            if move_selection(at, list.len(), k) {
                continue;
            }
            match k {
                Key::Escape => return Ok(Move::Back),
                Key::Next => return Ok(Move::Forward),
                Key::Help => self.help(step)?,
                Key::Tab => self.toggle(),
                Key::Left | Key::Right | Key::Enter | Key::Byte(b' ') => {
                    let back = k == Key::Left;
                    match field {
                        Next if back => return Ok(Move::Back),
                        Next => return Ok(Move::Forward),
                        Language => self.toggle(),
                        Zone => self.picker(field)?,
                        User | Host | Display => self.edit_name(field)?,
                        Keyboard | Locale if matches!(k, Key::Enter | Key::Byte(b' ')) => {
                            self.picker(field)?
                        }
                        Locale => cycle(
                            &mut self.settings.locale,
                            &locales().collect::<Vec<_>>(),
                            back,
                        ),
                        Keyboard => cycle(
                            &mut self.settings.keyboard,
                            &keyboards().collect::<Vec<_>>(),
                            back,
                        ),
                        Desktop => cycle(&mut self.settings.desktop, &DESKTOPS, back),
                        Network => self.ethernet(k)?,
                        Utilities => self.settings.utilities = !self.settings.utilities,
                        Template => {
                            self.settings.draft = !self.settings.draft;
                            self.settings.extras = 0;
                        }
                        Package(n) => {
                            self.settings.draft = false;
                            self.settings.extras ^= 1 << n;
                        }
                    }
                }
                _ => (),
            }
        }
    }

    fn drive(&mut self, problem: &mut String) -> io::Result<DriveChoice> {
        use Key::*;
        let (mut drives, mut at) = drive_list(Disk::list(true), None, problem, self.theme);
        let mut typed = String::new();
        loop {
            let t = self.theme;
            let message = if !problem.is_empty() {
                problem.as_str()
            } else if drives.is_empty() {
                t.t(
                    "Подходящих дисков нет. F5 повторяет поиск.",
                    "No eligible disk. Press F5 to rescan.",
                )
            } else {
                t.t(
                    "Проверим весь диск до начала записи.",
                    "The entire drive will be checked before writing.",
                )
            };
            let k = self.event(|f| {
                let a = page(f, t, 3, t.t("Выберите диск", "Choose a disk"));
                f.fit(a.x, a.y, a.w, message, if problem.is_empty() {TEXT} else {BAD}, BG);
                let roomy = a.h >= 28;
                let stride = if roomy {4} else if a.h >= 22 {2} else {1};
                let max = if roomy {((a.h-14)/stride).min(6)} else if a.h >= 22 {5} else {3};
                let start = view_port(at,drives.len(),max);
                let y = a.y + if roomy {3} else {2};
                let head = if typed.is_empty() {
                    t.t("ДИСК", "DRIVE").to_string()
                } else {
                    format!("> {typed}")
                };
                f.fit(a.x+2, y, 18, &head, TEAL, BG);
                f.text(a.x+22, y, t.t("МОДЕЛЬ", "MODEL"), QUIET, BG);
                f.end(a.right()-3, y, t.t("РАЗМЕР", "SIZE"), QUIET, BG);
                let pad = usize::from(roomy);
                for (i,d) in drives.iter().enumerate().skip(start).take(max) {
                    let row = y + 1 + pad + stride*(i-start);
                    let (fg,bg) = if i==at {(BG,MINT)} else {(INK,PANEL)};
                    f.block(a.x, row-pad, a.w, 1+2*pad, bg);
                    f.fit(a.x+2, row, 19, &format!("/dev/{}", d.name), fg,bg);
                    f.fit(a.x+22, row, a.w-43, model(d), fg,bg);
                    f.end(a.right()-3, row, &format!("{} MiB", d.size>>20), fg,bg);
                }
                let base = y + stride*drives.len().min(max) + 2;
                if let Some(d) = drives.get(at) {
                    let serial = if d.serial=="-" {t.t("нет","unavailable")} else {&d.serial};
                    f.fit(a.x+2, base, a.w-14, &format!("SN  {serial}"), TEXT,BG);
                    f.end(a.right()-2, base, &format!("{} / {}", at+1,drives.len()), TEAL,BG);
                }
                let limits = t.t(
                    "Нужен пустой диск без разделов от 512 МиБ до 16 ТиБ, сектор 512 байт. USB и съёмные носители исключены.",
                    "Use a blank drive with no partitions, 512 MiB to 16 TiB, 512-byte sectors. USB and removable drives are excluded."
                );
                let note = base + 1 + pad;
                let ih = (a.bottom()-note).min(6);
                info(f, Area{x:a.x,y:note,w:a.w,h:ih},t.t("Требования","Requirements"),limits,TEAL);
                if a.bottom() >= note + ih + 3 {
                    let layout = if t.workstation { "GPT   /   EFI 128 MiB   /   LUKS2 + ext4" }
                                 else { "GPT   /   EFI 128 MiB   /   ext4" };
                    f.text(a.x+1, note+ih+1, layout, TEXT, BG);
                }
                footer(f,t,Area::screen(f), &[
                    ("↑↓", t.t("Диск", "Drive")),
                    ("Enter", t.t("Проверить", "Check")),
                    ("F3", t.t("Обзор", "All")),
                    ("F5", t.t("Поиск", "Rescan")),
                    ("Esc", t.t("Назад", "Back"))
                ], "");
            })?;
            if move_selection(&mut at, drives.len(), k) {
                typed.clear();
                problem.clear();
                continue;
            }
            if k == Rescan || (k == Enter && typed == "rescan") {
                typed.clear();
                problem.clear();
                (drives, at) = drive_list(Disk::list(true), None, problem, t);
                continue;
            }
            match k {
                Escape => return Ok(DriveChoice::Back),
                Enter if typed == "off" => return Ok(DriveChoice::Exit),
                Help => self.help(3)?,
                Inventory => {
                    self.inventory()?;
                    // Never carry a typed target or a stale disk across a rescan.
                    typed.clear();
                    if let Some(previous) = drives.get(at) {
                        (drives, at) =
                            drive_list(Disk::list(true), Some(previous), problem, self.theme);
                    }
                }
                Tab => {
                    self.toggle();
                    problem.clear();
                }
                Enter if !drives.is_empty() && (typed.is_empty() || typed == drives[at].name) => {
                    return Ok(DriveChoice::Check(drives.remove(at)));
                }
                Enter => {
                    *problem = t
                        .t(
                            "Выберите диск из списка или обновите список.",
                            "Select a listed disk or rescan.",
                        )
                        .into();
                    typed.clear();
                }
                Clear => typed.clear(),
                Backspace | Delete => {
                    typed.pop();
                }
                Byte(c) if typed.len() < 32 => {
                    // Preserve invalid characters as invalid. Never silently turn
                    // a mistyped device name into a valid device selection.
                    typed.push(if c.is_ascii_alphanumeric() {
                        c as char
                    } else {
                        '?'
                    });
                    if let Some(i) = drives.iter().position(|d| d.name.starts_with(&typed)) {
                        at = i;
                    }
                }
                _ => (),
            }
        }
    }

    fn reading(&mut self, disk: &Disk, done: u64) -> io::Result<()> {
        let t = self.theme;
        self.status(|f| {
            let a = page(f, t, 3, t.t("Проверка диска", "Checking disk"));
            let y = a.y + 1;
            f.text(
                a.x,
                y,
                &format!("/dev/{}   /   {} MiB", disk.name, disk.size >> 20),
                WHITE,
                BG,
            );
            f.end(
                a.right(),
                y,
                &format!("{}%", 100 * done / disk.size),
                MINT,
                BG,
            );
            design::meter(f, a, y + 2, done, disk.size);
            f.text(
                a.x,
                y + 4,
                &format!("{} / {} MiB", done >> 20, disk.size >> 20),
                TEXT,
                BG,
            );
            info(
                f,
                Area {
                    x: a.x,
                    y: y + 7,
                    w: a.w,
                    h: 5,
                },
                t.t("Только чтение", "Read only"),
                t.t(
                    "Проверяем каждый блок. Если на диске есть данные, установка остановится.",
                    "Scanning each block. The installer will stop if the disk contains data.",
                ),
                TEAL,
            );
            footer(
                f,
                t,
                Area::screen(f),
                &[("Esc", t.t("Прервать", "Cancel"))],
                "",
            );
        })?;
        if pending(0)? && key()? == Key::Escape {
            return Err(io::Error::new(io::ErrorKind::Interrupted, "cancelled"));
        }
        Ok(())
    }

    fn password(&mut self, login: Option<&str>) -> io::Result<Option<Password>> {
        use Key::*;
        let disk = login.is_some();
        let mut first: Option<Password> = None;
        let mut input = Password::empty();
        let mut warning = "";
        flush_keys()?;
        loop {
            let t = self.theme;
            let name = self.settings.user.clone();
            let repeat = first.is_some();
            let k=self.event(|f|{
                let title=if disk{t.t("Фраза разблокировки диска","Disk passphrase")}else{t.t("Пароль для входа","Login password")};
                let a=page(f,t,4,title);
                let label=if disk {t.t("ДАННЫЕ  /  LUKS2","DATA  /  LUKS2").to_owned()}
                    else { format!("{}  /  {name}",t.t("ПОЛЬЗОВАТЕЛЬ","ACCOUNT")) };
                f.text(a.x,a.y,&label,TEAL,BG);
                f.end(a.right(),a.y,if disk{"16 - 128  /  US"}else{"10 - 128  /  US"},TEXT,BG);
                let y=a.y+if a.h>=22{4}else{2};
                let dist=if a.h>=22{4}else{2};
                let padding=dist==4;
                let filled=if t.preview {t.t("Enter для примера","Enter for sample")}else if input.filled() {"••••••••"}else {"_"};
                let prompt=if disk{t.t("Новая фраза","New disk passphrase")}else{t.t("Новый пароль","New password")};
                row(f,a,y,prompt,if repeat{t.t("Введено","Ready")}else{filled},!repeat,padding,false);
                let again=if disk {t.t("Повторите фразу","Repeat disk passphrase")}else{t.t("Повторите пароль","Confirm password")};
                row(f,a,y+dist,again,if repeat{filled}else{" "},repeat,padding,false);
                let note=y+dist+if padding{3}else{2};
                f.fit(a.x,note,a.w,warning,BAD,BG);
                let detail=if t.preview {
                    t.t("Это демонстрация. Просто нажмите Enter в обоих полях. Вводить личные данные не нужно.",
                        "This is a demo. Press Enter in both fields. Do not enter real credentials.")
                }else if disk {
                    t.t("Используйте другую фразу от 16 до 128 печатных символов US. Она понадобится при каждой загрузке. Запасного ключа нет.",
                        "Use a different phrase of 16 to 128 printable US characters. You need it at every boot. There is no recovery key.")
                }else{
                    t.t("От 10 до 128 байт. Используйте раскладку US. Точки показывают наличие ввода и скрывают длину пароля.",
                        "Use 10 to 128 bytes on the US keyboard. The dots indicate input and hide its length.")
                };
                info(f,Area{x:a.x,y:note+2,w:a.w,h:(a.bottom()-note-2).min(6)},
                    if t.preview {t.t("Пример","Sample")}else if disk{t.t("Сохраните фразу","Keep it safe")}else{t.t("Скрытый ввод","Hidden input")},
                    detail,if disk{GOLD}else{TEAL});
                footer(f,t,Area::screen(f),&[("Enter",t.t("Далее","Next")),("Ctrl+U",t.t("Очистить","Clear")),("Esc",t.t("Назад","Back"))],"US");
            })?;
            match k {
                Tab => {
                    self.toggle();
                    warning = "";
                }
                Escape => {
                    if repeat {
                        first = None;
                        input = Password::empty();
                        warning = "";
                    } else {
                        return Ok(None);
                    }
                }
                Clear => {
                    input = Password::empty();
                    warning = "";
                }
                Backspace | Delete => {
                    input.erase();
                    warning = "";
                }
                Byte(b) if !t.preview => {
                    input.push(b);
                    warning = "";
                }
                Enter => {
                    if let Some(saved) = first.take() {
                        if input.matches(&saved) {
                            return Ok(Some(saved));
                        }
                        warning = if disk {
                            t.t(
                                "Фразы не совпадают. Введите обе заново.",
                                "Disk passphrases do not match. Try again.",
                            )
                        } else {
                            t.t(
                                "Пароли не совпадают. Введите оба заново.",
                                "Passwords do not match. Try again.",
                            )
                        };
                        input = Password::empty();
                        continue;
                    }
                    if input.validate().is_err() {
                        warning = if disk {
                            t.t(
                                "Нужна фраза от 16 до 128 символов US.",
                                "Use a disk passphrase of 16 to 128 US characters.",
                            )
                        } else {
                            t.t(
                                "Введите от 10 до 128 байт без управляющих символов.",
                                "Use 10 to 128 bytes without control characters.",
                            )
                        };
                        input = Password::empty();
                        continue;
                    }
                    #[cfg(workstation)]
                    if let Some(hash) = login {
                        if input.check_disk().is_err() {
                            warning = t.t(
                                "Нужна фраза от 16 до 128 символов US.",
                                "Use a disk passphrase of 16 to 128 US characters.",
                            );
                            input = Password::empty();
                            continue;
                        }
                        if secret::check_separate(hash, &input).is_err() {
                            warning = t.t(
                                "Фраза диска должна отличаться от пароля входа.",
                                "Use different credentials for disk and login.",
                            );
                            input = Password::empty();
                            continue;
                        }
                    }
                    first = Some(input);
                    input = Password::empty();
                    warning = "";
                    flush_keys()?;
                }
                _ => (),
            }
        }
    }

    fn authenticate(&mut self) -> io::Result<Option<Auth>> {
        loop {
            let Some(pass) = self.password(None)? else {
                return Ok(None);
            };
            let login = pass.hash().map_err(io::Error::other)?;
            drop(pass);
            #[cfg(workstation)]
            {
                let Some(pass) = self.password(Some(&login))? else {
                    continue;
                };
                return Ok(Some(Auth { login, pass }));
            }
            #[cfg(not(workstation))]
            return Ok(Some(Auth { login }));
        }
    }

    fn review(&mut self, disk: &Disk) -> io::Result<Move> {
        use Key::*;
        let data = crate::data_mib(disk.size)?;
        let confirm = format!("install {}", disk.name);
        let shell = self.shell;
        let mut input = String::new();
        let mut mismatch = false;
        let mut scroll: usize = 0;
        flush_keys()?;
        loop {
            let t = self.theme;
            let kern = if self.edition.kernshuffle {
                "Linux 7.4.0 + KernShuffle"
            } else {
                "Linux 7.4.0"
            };
            let s = self.settings.clone();
            let extras = package_list(t, &s);
            let k = self.event(|f| {
                let a = page(f, t, 5, t.t("Проверьте установку", "Review installation"));
                let spacious = a.h >= 25;
                let x = a.x;
                let title = format!("/dev/{}   /   {} MiB", disk.name, disk.size >> 20);
                f.text(x, a.y, &title, MINT, BG);
                f.end(a.right(), a.y, "GPT  /  UEFI", TEXT, BG);
                let mut y = a.y + 1;
                f.fit(
                    x,
                    y,
                    a.w,
                    &format!("{}   SN  {}", model(disk), disk.serial),
                    TEXT,
                    BG,
                );
                y += if spacious { 3 } else { 1 };
                let n = ((a.w as u64 * 128 / (data + 128)) as usize).clamp(1, a.w - 2);
                f.bar(x, y, n, SEA);
                f.bar(x + n + 1, y, a.w - n - 1, MINT);
                let enc = if t.workstation {
                    "LUKS2 + ext4"
                } else {
                    t.t("ext4 без шифрования", "ext4 unencrypted")
                };
                f.text(
                    x,
                    y + 1,
                    t.t("128 MiB  EFI  /  открытый", "128 MiB  EFI  /  open"),
                    TEAL,
                    BG,
                );
                f.end(a.right(), y + 1, &format!("{data} MiB  {enc}"), MINT, BG);
                y += if spacious { 4 } else { 2 };
                let choice = if s.utilities { "uutils" } else { "BusyBox" };
                let net = if !s.ipv4.is_empty() {
                    network_label(t, &s)
                } else if s.network {
                    "DHCPv4"
                } else {
                    t.t("вручную", "manual")
                };
                let person = format!("{}@{}", s.user, s.host);
                let session = if t.workstation {
                    format!("{}  /  {net}  /  {choice}", desktop(t, &s.desktop))
                } else {
                    "Console  /  BusyBox".into()
                };
                let os = format!("{kern}  /  ninit");
                let local = format!(
                    "{}  /  {}  /  {}",
                    s.zone,
                    s.language.to_ascii_uppercase(),
                    s.keyboard.to_ascii_uppercase()
                );
                let mut pairs = vec![
                    (t.t("Система", "System"), os.as_str()),
                    (t.t("Вход", "Login"), person.as_str()),
                ];
                if !s.display.is_empty() {
                    pairs.push((t.t("Имя", "Full name"), &s.display));
                }
                pairs.extend([
                    (t.t("Регион", "Region"), local.as_str()),
                    (t.t("Локаль", "Locale"), s.locale.as_str()),
                    (t.t("Сеанс", "Session"), session.as_str()),
                ]);
                if let Some(value) = shell {
                    pairs.push((t.t("Оболочка", "Shell"), value));
                }
                if !s.ipv4.is_empty() {
                    pairs.push(("IPv4", &s.ipv4));
                }
                pairs.push((t.t("Профиль", "Profile"), &extras));
                let lines = review_lines(pairs, a.w - 12);
                let prompt = a.bottom() - if spacious { 5 } else { 4 };
                let room = prompt - y - 1;
                let stride = if spacious && lines.len() * 2 <= room {
                    2
                } else {
                    1
                };
                let visible = room / stride;
                scroll = scroll.min(lines.len().saturating_sub(visible));
                for (i, (label, value)) in lines.iter().skip(scroll).take(visible).enumerate() {
                    let r = y + i * stride;
                    f.text(x, r, label, QUIET, BG);
                    f.fit(x + 12, r, a.w - 12, value, INK, BG);
                }
                if visible < lines.len() && !mismatch {
                    let count =
                        format!("↑↓  {}-{} / {}", scroll + 1, scroll + visible, lines.len());
                    f.end(a.right(), prompt - 1, &count, TEAL, BG);
                } else if spacious && !t.preview {
                    f.text(
                        x,
                        prompt - 1,
                        t.t(
                            "Пустая строка отменяет установку.",
                            "An empty line cancels installation.",
                        ),
                        QUIET,
                        BG,
                    );
                }
                let y = prompt;
                let instruction = if t.preview {
                    t.t(
                        "Предпросмотр. Нажмите Enter для имитации.",
                        "Preview. Press Enter to simulate.",
                    )
                    .to_owned()
                } else {
                    format!(
                        "{}  {confirm}",
                        t.t(
                            "Чтобы записать на диск, введите",
                            "To write this disk, type"
                        )
                    )
                };
                f.fit(
                    x,
                    y,
                    a.w,
                    &instruction,
                    if t.preview { MINT } else { GOLD },
                    BG,
                );
                edit_box(f, a, y + 2, &input, false);
                if mismatch {
                    f.fit(
                        x,
                        y - 1,
                        a.w,
                        t.t(
                            "Подтверждение не совпало. Диск не изменён.",
                            "Confirmation did not match. Disk unchanged.",
                        ),
                        BAD,
                        BG,
                    );
                }
                footer(
                    f,
                    t,
                    Area::screen(f),
                    &[
                        ("Enter", t.t("Подтвердить", "Confirm")),
                        ("Esc", t.t("Назад", "Back")),
                        ("Ctrl+U", t.t("Очистить", "Clear")),
                    ],
                    "US",
                );
            })?;
            match k {
                Escape => return Ok(Move::Back),
                Up | PgUp => scroll = scroll.saturating_sub(if k == Up { 1 } else { 4 }),
                Down | PgDn => scroll += if k == Down { 1 } else { 4 },
                Home => scroll = 0,
                End => scroll = usize::MAX,
                Enter if input == confirm || (t.preview && input.is_empty()) => {
                    return Ok(Move::Forward)
                }
                Enter if input.is_empty() => return Ok(Move::Choose),
                Enter => {
                    input.clear();
                    mismatch = true;
                }
                Backspace | Delete => {
                    input.pop();
                    mismatch = false;
                }
                Clear => {
                    input.clear();
                    mismatch = false;
                }
                Tab => self.toggle(),
                Help => self.help(5)?,
                Byte(b) if input.len() < 64 => {
                    input.push(if (32..=126).contains(&b) {
                        b as char
                    } else {
                        '?'
                    });
                    mismatch = false;
                }
                _ => (),
            }
        }
    }

    fn progress(&mut self, disk: &Disk, stage: usize) -> io::Result<()> {
        let t = self.theme;
        let done = stage == 5;
        let user = self.settings.user.clone();
        let serial = self.edition.serial;
        self.status(|f|{
            let title=if done {
                if t.preview {t.t("Демонстрация завершена","Demo complete")}
                else {t.t("Установка завершена","Installation complete")}
            } else if t.preview {t.t("Имитация установки","Simulated installation")}
            else {t.t("Установка NixithOS Next","Installing NixithOS Next")};
            let a=page(f,t,6,title);
            let labels=[
                t.t("Подготовка системы UEFI","Preparing the UEFI image"),
                t.t("Запись и проверка GPT","Writing and verifying GPT"),
                if t.workstation {t.t("Создание и проверка LUKS2","Creating and checking LUKS2")}
                    else {t.t("Проверка раздела данных","Checking the data partition")},
                t.t("Создание ext4 и учётной записи","Creating ext4 and the local account"),
                t.t("Установка и проверка загрузки UEFI","Installing and verifying the EFI system"),
            ];
            let stride=if a.h>=22{2}else{1};
            let y=a.y+if stride==2{5}else{3};
            f.text(a.x,a.y,&format!("/dev/{}    {} MiB",disk.name,disk.size>>20),INK,BG);
            f.end(a.right(),a.y,&format!("{} / 5",stage),MINT,BG);
            design::meter(f,a,a.y+if stride==2{2}else{1},stage as u64,5);
            for (i,text) in labels.iter().enumerate() {
                let (mark,fg)=if i<stage {("■",MINT)}else if i==stage{("►",LIME)}else{("○",QUIET)};
                f.text(a.x+2,y+i*stride,mark,fg,BG);
                f.text(a.x+6,y+i*stride,text,if i==stage {WHITE}else{TEXT},BG);
            }
            let at=y+5*stride+1;
            let body=if t.preview{
                t.t("Использован вымышленный диск. Никаких изменений на компьютере.","The disk is fictional. No changes were made to your computer.").into()
            } else if done && serial {
                format!("{} {user}.", t.t("При следующей загрузке войдите как","At the next boot, sign in as"))
            } else if done {
                let action=if t.workstation { t.t("Разблокируйте диск, затем войдите как","Unlock the disk, then sign in as") }
                           else { t.t("Войдите как","Sign in as") };
                format!("{action} {user}. {}",t.t("После выключения загрузитесь с диска без ISO.","Boot from the disk without the ISO after poweroff."))
            } else { t.t("Не выключайте компьютер и не отключайте накопитель. Проверяем каждый записанный раздел.",
                         "Keep the computer powered on and the disk connected. Each partition is verified after writing.").into() };
            info(f,Area{x:a.x,y:at,w:a.w,h:(a.bottom()-at).min(6)},
                if t.preview{t.t("Без записи","Read only")}else if done{t.t("Первый запуск","First boot")}else{t.t("Идёт запись","Writing disk")},
                &body,if done||t.preview{MINT}else{GOLD});
            footer(f,t,Area::screen(f),&[],if done {t.t("Готово","Ready")}else{"Linux 7.4.0"});
        })
    }

    fn failure(&mut self, error: &io::Error) -> io::Result<()> {
        let t = self.theme;
        self.term.invalidate();
        self.status(|f|{
            let a=page(f,t,6,t.t("Установка прервана","Installation stopped"));
            info(f,Area{h:6,..a},t.t("Ошибка записи или проверки","Write or verification failed"),&error.to_string(),BAD);
            f.wrapped(a.x,a.y+8,a.w,4,t.t("Возможна частичная запись. Не загружайтесь с этого диска. Предыдущий снимок ВМ сохранён.",
                "The drive may be partially written. Do not boot from it. The previous VM snapshot is unchanged."),INK,BG);
        })?;
        std::thread::sleep(Duration::from_secs(8));
        Ok(())
    }

    pub fn run(mut self) -> io::Result<()> {
        let mut positions = [0; 3];
        let mut stage = 0;
        let mut notice = String::new();
        loop {
            match stage {
                0 => {
                    if self.start()? == Move::Exit {
                        return Ok(());
                    } else {
                        stage = 1;
                    }
                }
                1..=3 => {
                    let result = self.configure(stage - 1, &mut positions[stage - 1])?;
                    stage = if result == Move::Back {
                        stage - 1
                    } else {
                        stage + 1
                    };
                }
                4 => {
                    let disk = match self.drive(&mut notice)? {
                        DriveChoice::Back => {
                            stage = 3;
                            notice.clear();
                            continue;
                        }
                        DriveChoice::Exit => return Ok(()),
                        DriveChoice::Check(disk) => disk,
                    };
                    notice.clear();
                    let checked = self
                        .reading(&disk, 0)
                        .and_then(|_| disk.blank(|n| self.reading(&disk, n)));
                    let file = match checked {
                        Ok(file) => file,
                        Err(e) => {
                            notice = if e.kind() == io::ErrorKind::Interrupted {
                                self.theme.t(
                                    "Проверка отменена. Диск не изменён.",
                                    "Check cancelled. Disk unchanged.",
                                )
                            } else if e.to_string().contains("Non-empty disk") {
                                self.theme.t(
                                    "На диске найдены данные. Запись запрещена.",
                                    "Non-empty disk. No changes made.",
                                )
                            } else {
                                self.theme.t(
                                    "Диск недоступен. Обновите список устройств.",
                                    "Disk unavailable. Rescan the devices.",
                                )
                            }
                            .into();
                            continue;
                        }
                    };
                    loop {
                        let Some(auth) = self.authenticate()? else {
                            break;
                        };
                        match self.review(&disk)? {
                            Move::Back => continue,
                            Move::Choose => {
                                notice = self
                                    .theme
                                    .t(
                                        "Установка отменена. Диск не изменён.",
                                        "Cancelled. No changes made.",
                                    )
                                    .into();
                                break;
                            }
                            Move::Forward => {
                                let settings = self.settings.clone();
                                let result =
                                    crate::install_ready(&disk, file, &settings, auth, |n| {
                                        // Once writes have begun, lost display output must not interrupt disk setup.
                                        let _ = self.progress(&disk, n);
                                    });
                                if let Err(e) = result {
                                    let _ = self.failure(&e);
                                    return Err(e);
                                }
                                self.progress(&disk, 5)?;
                                std::thread::sleep(Duration::from_secs(if self.theme.preview {
                                    2
                                } else {
                                    4
                                }));
                                return Ok(());
                            }
                            Move::Exit => unreachable!(),
                        }
                    }
                }
                _ => unreachable!(),
            }
        }
    }
}

fn model(d: &Disk) -> &str {
    if d.model != "-" {
        &d.model
    } else if d.name.starts_with("vd") {
        "VirtIO"
    } else if d.name.starts_with("nvme") {
        "NVMe"
    } else {
        "SATA / SCSI"
    }
}

fn russian(key: char) -> char {
    const US: &str = "`qwertyuiop[]asdfghjkl;'zxcvbnm,./~QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>?";
    const RU: &str = "ёйцукенгшщзхъфывапролджэячсмитьбю.ЁЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,";
    US.chars()
        .zip(RU.chars())
        .find_map(|(a, b)| (a == key).then_some(b))
        .unwrap_or(key)
}

fn region_label(t: Theme, code: &str) -> &'static str {
    let code = code
        .strip_prefix("us,")
        .unwrap_or(code)
        .trim_end_matches(".UTF-8");
    match code {
        "C" => t.t("Нейтральная", "Neutral"),
        "us" | "en_US" => t.t("США", "United States"),
        "gb" | "en_GB" => t.t("Великобритания", "United Kingdom"),
        "ru" | "ru_RU" => t.t("Россия", "Russia"),
        "ua" | "uk_UA" => t.t("Украина", "Ukraine"),
        "by" | "be_BY" => t.t("Беларусь", "Belarus"),
        "kz" | "kk_KZ" => t.t("Казахстан", "Kazakhstan"),
        "de" | "de_DE" => t.t("Германия", "Germany"),
        "fr" | "fr_FR" => t.t("Франция", "France"),
        "es" | "es_ES" => t.t("Испания", "Spain"),
        "it" | "it_IT" => t.t("Италия", "Italy"),
        "br" | "pt_BR" => t.t("Бразилия", "Brazil"),
        "pt" | "pt_PT" => t.t("Португалия", "Portugal"),
        "pl" | "pl_PL" => t.t("Польша", "Poland"),
        "cz" | "cs_CZ" => t.t("Чехия", "Czechia"),
        "nl_NL" => t.t("Нидерланды", "Netherlands"),
        "se" | "sv_SE" => t.t("Швеция", "Sweden"),
        "fi" | "fi_FI" => t.t("Финляндия", "Finland"),
        "no" => t.t("Норвегия", "Norway"),
        "dk" => t.t("Дания", "Denmark"),
        "tr" | "tr_TR" => t.t("Турция", "Turkey"),
        "zh_CN" => t.t("Китай", "China"),
        "jp" | "ja_JP" => t.t("Япония", "Japan"),
        "ko_KR" => t.t("Южная Корея", "South Korea"),
        _ => "",
    }
}

fn network_label(t: Theme, s: &Settings) -> &'static str {
    if !s.ipv4.is_empty() {
        t.t("Статический IP", "Static IPv4")
    } else if s.network {
        "DHCPv4"
    } else {
        t.t("Вручную", "Manual")
    }
}

fn desktop(t: Theme, setting: &str) -> &'static str {
    match setting {
        "iwc" => "IWC",
        "console" => t.t("Консоль", "Console"),
        _ => t.t("Авто", "Auto"),
    }
}

fn package_list(t: Theme, s: &Settings) -> String {
    if s.draft {
        return t.t("Rune из ISO", "Rune from ISO").into();
    }
    let mut result = String::from("hello, ripgrep");
    for (i, name) in PERSONAL_EXTRAS[..PACKAGE_COUNT].iter().enumerate() {
        if s.extras & (1 << i) != 0 {
            result.push_str(", ");
            result.push_str(name);
        }
    }
    result
}

fn review_lines<'a>(pairs: Vec<(&'a str, &'a str)>, width: usize) -> Vec<(&'a str, &'a str)> {
    let mut lines = Vec::new();
    for (mut label, mut rest) in pairs {
        while let Some((at, ch)) = rest.char_indices().nth(width) {
            let at = if ch == ' ' {
                at
            } else {
                rest[..at].rfind(' ').filter(|&i| i > 0).unwrap_or(at)
            };
            lines.push((label, &rest[..at]));
            rest = rest[at..].trim_start_matches(' ');
            label = "";
        }
        lines.push((label, rest));
    }
    lines
}

fn edit_box(f: &mut Frame, a: Area, y: usize, input: &str, select: bool) {
    let w = a.w;
    f.block(a.x, y - 1, w, 3, WELL);
    f.text(a.x + 2, y, "►", MINT, WELL);
    let at = len(input).saturating_sub(w - 9);
    let offset = input.char_indices().nth(at).map_or(input.len(), |(i, _)| i);
    let visible = &input[offset..];
    if select {
        f.text(a.x + 5, y, visible, BG, MINT);
    } else {
        f.text(a.x + 5, y, visible, WHITE, WELL);
        f.point(a.x + 5 + len(visible), y, '▌', MINT, WELL);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn overview_rechecks_the_whole_identity_and_preserves_warnings() {
        let t = Theme {
            ru: false,
            workstation: true,
            preview: false,
        };
        let mut message = String::from("Non-empty disk. No changes made.");
        let chosen = ("vda", 17);
        let other = ("vdb", 4);
        let (list, at) = drive_list(Ok(vec![other, chosen]), Some(&chosen), &mut message, t);
        assert_eq!(list[at], chosen);
        assert!(message.starts_with("Non-empty"));
        for changed in [vec![other], vec![("vda", 18), other], vec![]] {
            let (list, at) = drive_list(Ok(changed), Some(&chosen), &mut message, t);
            assert!(list.is_empty());
            assert_eq!(at, 0);
            assert!(message.contains("Drive changed") && message.contains("F5"));
        }
        let failure = Err(io::Error::other("no sysfs"));
        let (list, _) = drive_list(failure, Some(&chosen), &mut message, t);
        assert!(list.is_empty() && message.contains("Cannot read") && message.contains("F5"));
        assert_eq!(
            drive_list(Ok(vec![other]), None, &mut message, t),
            (vec![other], 0)
        );
    }

    #[test]
    fn list_selection_and_filtering() {
        let mut i = 0;
        assert!(move_selection(&mut i, 5, Key::Up));
        assert_eq!(i, 4);
        assert!(move_selection(&mut i, 5, Key::Down));
        assert_eq!(i, 0);
        assert!(!move_selection(&mut i, 0, Key::End));
        assert_eq!(view_port(40, 55, 7), 37);
        assert_eq!(view_port(54, 55, 7), 48);
        assert_eq!(view_port(0, 0, 7), 0);
    }
    #[test]
    fn nith_prefills_are_optional_and_keep_account_and_package_choices() {
        let header = "nith-system-2\nhostname\tDesk-7\ninit\tninit\ndesktop\tiwc\n";
        let zones = ["UTC".into(), "Europe/Moscow".into()];
        let full = format!("{header}setup\tlanguage\tru\nsetup\tlocale\tru_RU.UTF-8\nsetup\ttimezone\tEurope/Moscow\nsetup\tkeyboard\tus,de\nsetup\tnetwork\tmanual\n");
        let mut settings = Settings {
            user: "anna".into(),
            language: "en".into(),
            draft: false,
            extras: 2,
            ..Default::default()
        };
        let mut expected = settings.clone();
        expected.host = "Desk-7".into();
        expected.desktop = "iwc".into();
        expected.language = "ru".into();
        expected.locale = "ru_RU.UTF-8".into();
        expected.zone = "Europe/Moscow".into();
        expected.keyboard = "us,de".into();
        expected.network = false;
        apply_defaults(&mut settings, &full, &zones, false, false).unwrap();
        assert_eq!(settings, expected);
        apply_defaults(&mut settings, &full, &zones, true, false).unwrap();
        assert_eq!(settings.language, "en");
        let before = settings.clone();
        assert!(apply_defaults(
            &mut settings,
            &format!("{full}disk\tvda\n"),
            &zones,
            false,
            false
        )
        .is_err());
        assert_eq!(settings, before);
        apply_defaults(
            &mut settings,
            &format!("{header}setup\tnetwork\tdhcp\n"),
            &zones,
            false,
            true,
        )
        .unwrap();
        expected.language = "en".into();
        expected.network = true;
        assert_eq!(settings, expected);
    }

    #[test]
    fn static_network_is_preselected_and_dhcp_or_manual_clear_the_whole_address() {
        let header =
            "nith-system-2\nhostname\tDesk\ninit\tninit\ndesktop\tconsole\nsetup\tnetwork\t";
        let mut settings = Settings::default();
        for other in ["manual", "dhcp"] {
            let triple = "10.0.2.33/24 10.0.2.2 10.0.2.3";
            apply_defaults(
                &mut settings,
                &format!("{header}static {triple}\n"),
                &[],
                false,
                true,
            )
            .unwrap();
            assert!(!settings.network);
            assert_eq!(settings.ipv4, triple);
            let before = settings.clone();
            for wrong in [
                "static",
                "static 10.0.2.33/24 10.0.3.2 10.0.2.3",
                "static 10.0.2.33/24 10.0.2.2",
                "dhcp address",
            ] {
                assert!(apply_defaults(
                    &mut settings,
                    &format!("{header}{wrong}\n"),
                    &[],
                    false,
                    true
                )
                .is_err());
                assert_eq!(settings, before);
            }
            apply_defaults(
                &mut settings,
                &format!("{header}{other}\n"),
                &[],
                false,
                true,
            )
            .unwrap();
            assert_eq!(settings.network, other == "dhcp");
            assert!(settings.ipv4.is_empty());
        }
    }

    #[test]
    fn shell_default_requires_selected_applets_but_can_prefer_busybox() {
        let header = "nith-system-2\nhostname\tDesk\ninit\tninit\ndesktop\tconsole\n";
        let rust = format!("{header}setup\tutilities\tuutils\n");
        let rescue = format!("{header}setup\tutilities\tbusybox\n");
        let mut settings = Settings::default();
        let before = settings.clone();
        assert!(apply_defaults(&mut settings, &rust, &[], false, false).is_err());
        assert_eq!(settings, before);
        apply_defaults(&mut settings, &rust, &[], false, true).unwrap();
        assert!(settings.utilities);
        apply_defaults(&mut settings, &rescue, &[], false, true).unwrap();
        assert!(!settings.utilities);
        apply_defaults(&mut settings, &rescue, &[], false, false).unwrap();
        assert!(!settings.utilities);
    }

    #[test]
    fn personal_defaults_match_the_first_login_drafts_and_can_be_cleared() {
        let head =
            "nith-system-2\nhostname\tDesk\ninit\tninit\ndesktop\tconsole\nsetup\tnetwork\tdhcp\n";
        let mut settings = Settings::default();
        apply_defaults(&mut settings, head, &[], false, false).unwrap();
        assert!(settings.draft);
        for mask in 0..=u8::MAX {
            let value = defaults::personal(mask);
            let header = format!("{head}setup\tpersonal\t{value}\n");
            settings.draft = true;
            settings.extras = 0;
            let before = settings.clone();
            let applied = apply_defaults(&mut settings, &header, &[], false, true);
            if cfg!(workstation) || mask <= 7 {
                applied.unwrap();
                assert_eq!(settings.extras, mask);
                assert!(!settings.draft);
            } else {
                assert!(applied.is_err());
                assert_eq!(settings, before);
            }
        }
        let before = settings.clone();
        let bad = format!("{head}setup\tpersonal\tfd,jq,other\n");
        assert!(apply_defaults(&mut settings, &bad, &[], false, true).is_err());
        assert_eq!(settings, before);
    }

    #[test]
    fn profile_selection_shows_only_real_choices() {
        let t = Theme {
            ru: false,
            workstation: cfg!(workstation),
            preview: false,
        };
        let mut s = Settings {
            draft: false,
            ..Default::default()
        };
        for mask in 0..=if cfg!(workstation) { u8::MAX } else { 7 } {
            s.extras = mask;
            let text = package_list(t, &s);
            let names: Vec<_> = text.split(", ").collect();
            assert_eq!(names[..2], ["hello", "ripgrep"]);
            for (i, word) in PERSONAL_EXTRAS.iter().enumerate() {
                assert_eq!(names.contains(word), mask & (1 << i) != 0);
            }
        }
        let text = package_list(t, &s);
        let width = design::MIN_W - 4 - 12;
        let lines = review_lines(vec![("Profile", &text)], width);
        assert!(lines.iter().all(|(_, value)| len(value) <= width));
        assert_eq!(
            lines
                .iter()
                .map(|&(_, value)| value)
                .collect::<Vec<_>>()
                .join(" "),
            text
        );
        let mut ed = Edition {
            ascii: false,
            serial: true,
            template: false,
            preview: false,
            kernshuffle: false,
            uutils: false,
        };
        assert!(!fields(2, ed).contains(&Field::Template));
        ed.template = true;
        let software = fields(2, ed);
        assert_eq!(software.first(), Some(&Field::Template));
        assert_eq!(software.last(), Some(&Field::Next));
        assert_eq!(
            software[1..software.len() - 1],
            (0..PACKAGE_COUNT as u8)
                .map(Field::Package)
                .collect::<Vec<_>>()
        );
        assert!(!fields(1, ed).contains(&Field::Utilities));
        assert_eq!(fields(0, ed).contains(&Field::Keyboard), cfg!(workstation));
    }
}
