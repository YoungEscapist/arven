//! Unprivileged, keyboard-only front end. Return one enum value to the
//! controller. Never send text, a password, or a program name to it.
#[path = "../../console_install/raw_mode.rs"]
mod raw_mode;

use std::fs;
use std::io::{self, IsTerminal, Read, Write};
use std::os::unix::fs::MetadataExt;
use std::process::ExitCode;

const MINT: &str = "\x1b[1;38;5;122m";
const IRIS: &str = "\x1b[1;38;5;147m";
const DIM: &str = "\x1b[38;5;109m";
const AMBER: &str = "\x1b[1;38;5;215m";
const END: &str = "\x1b[0m";
const LINE: &str = "───────────────────────────────────────────────────────────────────";
const ACTION: &str = "/libexec/nixith/identity --uid";

fn invalid() -> io::Error {
    io::Error::other("invalid Access Lab menu state")
}

fn safe_text(path: &str) -> io::Result<String> {
    let file = fs::symlink_metadata(path)?;
    if !file.is_file()
        || file.uid() != 0
        || file.gid() != 0
        || file.nlink() != 1
        || file.mode() & 0o7777 != 0o444
        || file.len() > 4096
    {
        return Err(invalid());
    }
    let text = fs::read_to_string(path)?;
    if !text
        .bytes()
        .all(|b| b == b'\n' || (b' '..=b'~').contains(&b))
    {
        return Err(invalid());
    }
    Ok(text)
}

fn flag(s: &str) -> io::Result<bool> {
    match s {
        "0" => Ok(false),
        "1" => Ok(true),
        _ => Err(invalid()),
    }
}

fn canonical_u32(s: &str) -> io::Result<u32> {
    let value = s.parse::<u32>().map_err(|_| invalid())?;
    if value.to_string() != s {
        return Err(invalid());
    }
    Ok(value)
}

fn display() -> io::Result<u8> {
    let state = safe_text("/run/access-screen")?;
    let fields = state.split_ascii_whitespace().collect::<Vec<_>>();
    let &[provider, pin, locked, disabled, count, event, locale, info, pid, restarts] =
        fields.as_slice()
    else {
        return Err(invalid());
    };
    let doas = match provider {
        "doas-rs" => true,
        "sudo-rs" => false,
        _ => return Err(invalid()),
    };
    let (pid, restarts) = if doas {
        let pid = canonical_u32(pid)?;
        if pid <= 1 {
            return Err(invalid());
        }
        (pid, canonical_u32(restarts)?)
    } else {
        if pid != "0" || restarts != "0" {
            return Err(invalid());
        }
        (0, 0)
    };
    let who = fs::metadata("/proc/self")?;
    if who.uid() != 1000
        || who.gid() != 1000
        || !fs::read_to_string("/proc/self/status")?
            .lines()
            .any(|s| s == "NoNewPrivs:\t1")
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != "NixithAccessLab1"
        || !io::stdin().is_terminal()
        || !io::stdout().is_terminal()
        || !pin
            .strip_prefix("lab-")
            .is_some_and(|s| s.len() == 6 && s.bytes().all(|b| b.is_ascii_digit()))
        || !matches!(locale, "ru" | "en")
    {
        return Err(invalid());
    }
    let count = count.parse::<u32>().map_err(|_| invalid())?;
    let (locked, disabled, info) = (flag(locked)?, flag(disabled)?, flag(info)?);
    if event == "restarted" && !doas {
        return Err(invalid());
    }
    let lang = |ru: &'static str, en: &'static str| if locale == "ru" { ru } else { en };
    let switch = if doas {
        lang("Правило Nith", "Nith rule")
    } else {
        lang("Сеанс PAM", "PAM session")
    };
    let enabled = lang("вкл", "on");
    let inactive = lang("выкл", "off");
    let tag = if disabled { inactive } else { enabled };
    let user = if locked {
        lang("заблокирован", "locked")
    } else {
        lang("активен", "active")
    };
    let route = if doas { "ninit" } else { "PAM" };
    let notice = match event {
        "start" => lang(
            "Нажмите 1 и введите учебный код с этого экрана.",
            "Press 1 and enter the practice code shown here.",
        ),
        "ok" => lang(
            "Готово. Диагностика — UID 0, GID 0. Ваш UID остался 1000.",
            "Done. Diagnostic UID 0, GID 0. Your UID is still 1000.",
        ),
        "denied" => lang(
            "Отказ. Проверьте код и состояние доступа.",
            "Denied. Check the code and access settings.",
        ),
        "unavailable" => lang(
            "Ответ не получен. Нажмите 1 для нового запроса.",
            "No reply. Press 1 to make a new request.",
        ),
        "refused" => lang(
            "Без кода получен отказ. Команда не запускалась.",
            "Refused without a code. The command did not run.",
        ),
        "rotated" => lang(
            "Код изменён. Старый код больше не подходит.",
            "Code rotated. The old code is no longer valid.",
        ),
        "locked" => lang(
            "Вход demo заблокирован. Для возврата нажмите 4.",
            "Account locked. Press 4 to restore access.",
        ),
        "open" => lang(
            "Учётная запись demo снова активна.",
            "The demo account is active again.",
        ),
        "blocked" => lang(
            "Действие отключено. Для возврата нажмите 5.",
            "Action disabled. Press 5 to restore it.",
        ),
        "restored" => lang(
            "Действие включено. Подтвердите новый запрос.",
            "Action enabled. A new request needs a code.",
        ),
        "restarted" if doas => lang("Служба проверки перезапущена.", "Verifier restarted."),
        _ => return Err(invalid()),
    };
    let color = match event {
        "denied" | "blocked" | "locked" | "refused" | "unavailable" => AMBER,
        _ => MINT,
    };
    let mut tty = raw_mode::RawMode::start(true)?;
    print!("\x1b[0m\x1b[2J\x1b[H");
    println!("\n  {MINT}NIXITH{END}  {IRIS}Access Lab{END}     {provider}  {DIM}·  Linux 7.4.0  ·  PID 1 ninit{END}");
    println!("  {DIM}{LINE}{END}");
    println!("  demo {DIM}UID 1000{END}   {user}       {switch}  {IRIS}{tag}{END}");
    println!("  {DIM}{ACTION}{END}\n");
    if info {
        let path = if doas && disabled {
            "/etc/nixith/deny.nith"
        } else {
            "/etc/nixith/allow.nith"
        };
        let policy = safe_text(path)?;
        let (_, block) = policy.split_once("    access = {\n").ok_or_else(invalid)?;
        let (body, _) = block.split_once("\n    }\n").ok_or_else(invalid)?;
        println!("  {IRIS}access{END} = {{");
        for s in body.lines() {
            println!("      {}", s.strip_prefix("        ").ok_or_else(invalid)?);
        }
        println!("  }}\n");
        println!(
            "  {}",
            if doas {
                lang(
                    "ninit запускает nx-identity в отдельной сетевой среде.",
                    "ninit runs nx-identity in a private network namespace.",
                )
            } else {
                lang(
                    "Правило разрешает только эту команду. Сеанс проверяет PAM.",
                    "The rule names one command. PAM checks the session.",
                )
            }
        );
        println!(
            "  {}\n",
            lang(
                "Файлы действуют только до выключения ВМ.",
                "Files last only until the VM shuts down."
            )
        );
        println!(
            "  {MINT}I{END}  {}     {MINT}Q{END}  {}",
            lang("Назад", "Back"),
            lang("Выключить", "Power off")
        );
    } else {
        if doas {
            println!(
                "  {DIM}nx-verifier  PID {pid}    {}  {restarts}   ·  Rust + Rattle  544/544{END}",
                lang("Перезапуски", "Restarts")
            );
        }
        println!(
            "  {}   {MINT}{pin}{END}    {DIM}{}{END}",
            lang("Учебный код", "Practice code"),
            lang("Не вводите личные пароли", "Never type a personal password")
        );
        println!(
            "  {}  {count}    {DIM}{}  {route}{END}\n",
            lang("Выполнено", "Completed"),
            lang("Запуск через", "Via")
        );
        for (k, title) in [
            (1, lang("Проверить UID с кодом", "Run the identity check")),
            (2, lang("Попробовать без кода", "Try without a code")),
            (3, lang("Сменить учебный код", "Rotate the practice code")),
            (
                4,
                if locked {
                    lang("Разблокировать demo", "Unlock demo")
                } else {
                    lang("Заблокировать demo", "Lock demo")
                },
            ),
            (
                5,
                match (doas, disabled) {
                    (true, false) => lang("Отозвать правило Nith", "Revoke the Nith rule"),
                    (true, true) => lang("Вернуть правило Nith", "Restore the Nith rule"),
                    (false, false) => lang(
                        "Запретить открытие сеанса PAM",
                        "Deny opening a PAM session",
                    ),
                    (false, true) => lang(
                        "Разрешить открытие сеанса PAM",
                        "Allow opening a PAM session",
                    ),
                },
            ),
        ] {
            println!("  {IRIS}{k}{END}  {title}");
        }
        if doas {
            println!(
                "  {IRIS}6{END}  {}",
                lang("Перезапустить службу", "Restart verifier")
            );
        }
        println!("\n  {color}{notice}{END}");
        println!("  {DIM}{LINE}{END}");
        println!(
            "  {MINT}I{END}  {}     {MINT}L{END}  {}     {MINT}Q{END}  {}",
            lang("Правило", "Rule"),
            lang("English", "Русский"),
            lang("Выключить", "Power off")
        );
    }
    print!("\n  {IRIS}access › {END}");
    io::stdout().flush()?;
    let mut key = [0];
    let choice = loop {
        io::stdin().read_exact(&mut key)?;
        match key[0].to_ascii_lowercase() {
            b'1'..=b'5' if !info => break 10 + key[0] - b'1',
            b'6' if doas && !info => break 18,
            b'l' => break 15,
            b'i' => break 16,
            b'q' | 3 | 4 => break 17,
            _ => {}
        }
    };
    tty.restore()?;
    println!();
    Ok(choice)
}

fn main() -> ExitCode {
    ExitCode::from(display().unwrap_or(2))
}
