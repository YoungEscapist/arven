//! Local, fixed-vocabulary diagnostics. Never forward a helper's output,
//! environment, a rule, an address or a user's draft to the terminal.
#[path = "doctor_platform.rs"]
mod platform;
#[path = "doctor_profile.rs"]
mod profile;

use super::{active, optional, personal, selected, shown, text, ENTRY, SESSION};
use crate::{context, journal, require};
use std::fs;
use std::io;
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::process::{Command, Stdio};

const PLAN: &str = "/etc/nixith/access.plan";
const OFF: &[u8] = b"nith-access-1\tnone\t0\n";

fn helper(exe: &str, args: &[&str]) -> io::Result<std::process::Output> {
    Command::new(exe)
        .args(args)
        .current_dir("/")
        .env_clear()
        .env("PATH", "/bin")
        .stdin(Stdio::null())
        .output()
}

fn project() -> io::Result<bool> {
    let output = helper("/bin/nith", &["access", ENTRY])?;
    let installed = optional(Path::new(PLAN))?;
    let plan = installed.as_ref().map_or(OFF, |s| s.as_bytes());
    require(
        output.status.success() && output.stdout == plan,
        "access plan mismatch",
    )?;
    Ok(plan != OFF)
}

#[derive(Debug, PartialEq)]
enum Access {
    Simulation,
    RulesOnly,
    Disabled,
    AccountMismatch,
    Unavailable,
}

// A plain Workstation may ship the simulator without the optional Rattle
// checker. Never fall back to "check" after a failed or incomplete audit.
fn checker_mode(present: bool, help: &[u8]) -> Option<&'static str> {
    let text = std::str::from_utf8(help).ok()?;
    if !text
        .lines()
        .any(|line| line == "doas-rs [--plan FILE --passwd FILE] check")
    {
        return None;
    }
    let audited = text
        .lines()
        .any(|line| line.starts_with("doas-rs audit-self "));
    match (present, audited) {
        (true, true) => Some("audit-self"),
        (false, false) => Some("check"),
        _ => None,
    }
}

fn audit(enabled: io::Result<bool>) -> Access {
    match enabled {
        Ok(false) => return Access::Disabled,
        Err(_) => return Access::Unavailable,
        Ok(true) => (),
    }
    let present = match fs::symlink_metadata("/libexec/nixith/access-rattle") {
        Ok(_) => true,
        Err(e) if e.kind() == io::ErrorKind::NotFound => false,
        Err(_) => return Access::Unavailable,
    };
    let Ok(help) = helper("/bin/doas-rs", &["--help"]) else {
        return Access::Unavailable;
    };
    let Some(mode) = checker_mode(present, &help.stdout) else {
        return Access::Unavailable;
    };
    if !help.status.success() || !help.stderr.is_empty() {
        return Access::Unavailable;
    }
    let Ok(result) = helper("/bin/doas-rs", &[mode]) else {
        return Access::Unavailable;
    };
    match result.status.code() {
        Some(0)
            if mode == "check"
                && result.stdout.starts_with(b"valid simulation: doas-rs (")
                && result.stdout.ends_with(b" rules)\n")
                && result.stderr.is_empty() =>
        {
            Access::RulesOnly
        }
        Some(0)
            if mode == "audit-self"
                && result.stdout.starts_with(
                    b"Installed plan\nSimulation only  uid=1000  provider=doas-rs  ",
                )
                && result.stderr.is_empty() =>
        {
            Access::Simulation
        }
        Some(2)
            if result.stdout.is_empty()
                && result.stderr
                    == b"deny: subject and uid do not match the account database\n" =>
        {
            Access::AccountMismatch
        }
        _ => Access::Unavailable,
    }
}

fn tools() -> io::Result<usize> {
    let plan = optional(Path::new("/etc/nixith/uutils.plan"))?;
    let catalog = text(Path::new("/etc/nixith/uutils.available"))?;
    let names = selected(plan.as_deref().unwrap_or("nith-uutils-1\n"), &catalog)?;
    let dir = Path::new("/libexec/uutils");
    if names.is_empty() {
        require(
            !dir.try_exists()? || fs::read_dir(dir)?.next().is_none(),
            "unexpected uutils",
        )?;
        return Ok(0);
    }
    let binary = dir.join("coreutils").symlink_metadata()?;
    require(
        binary.is_file() && binary.mode() & 0o111 != 0,
        "missing coreutils",
    )?;
    require(
        fs::read_dir(dir)?.count() == names.len() + 1,
        "unexpected tool count",
    )?;
    for name in &names {
        require(
            fs::read_link(dir.join(name))? == Path::new("coreutils"),
            "wrong tool",
        )?;
    }
    Ok(names.len())
}

fn draft() -> io::Result<()> {
    let path = Path::new(context::PROJECT).join(context::ENTRY);
    let meta = personal::draft_metadata(&path)?;
    require(
        meta.len() > 0 && meta.len() <= journal::MAX as u64 && meta.mode() & 0o400 != 0,
        "invalid draft size or permissions",
    )
}

struct Report {
    ru: bool,
    failed: bool,
}

impl Report {
    fn choose<'a>(&self, en: &'a str, ru: &'a str) -> &'a str {
        if self.ru {
            ru
        } else {
            en
        }
    }

    fn line(&mut self, pass: bool, en: &str, ru: &str) {
        self.failed |= !pass;
        let mark = if pass { "ok" } else { "!!" };
        reportln!("[{mark}] {}", self.choose(en, ru));
    }

    fn check(&mut self, pass: bool, en: &str, ru: &str) {
        if pass {
            self.line(true, en, ru);
        } else {
            self.line(
                false,
                &format!("Expected {en}"),
                &format!("Не подтверждено — {ru}"),
            );
        }
    }
}

pub(super) fn run(russian: bool) -> io::Result<()> {
    let mut r = Report {
        ru: russian,
        failed: false,
    };
    reportln!(
        "NixithOS Next  /  {}",
        r.choose("System check", "Проверка системы")
    );
    let [kernel, init, nnp, state] = platform::check();
    r.check(kernel, "Linux 7.4.0", "Linux 7.4.0");
    r.check(init, "PID 1 is ninit", "PID 1 — ninit");
    r.check(nnp, "NoNewPrivs is on", "NoNewPrivs включён");
    r.check(
        state,
        "/state on a LUKS2 mapping, ext4, read-write",
        "/state на томе LUKS2, ext4, чтение и запись",
    );

    let policy = project();
    r.check(
        policy.is_ok(),
        "Nith project matches installed access plan",
        "Правила доступа совпали с проектом Nith",
    );
    let count = tools();
    match active(Path::new(SESSION)) {
        Ok(fields) if fields["utilities"] != "uutils" || count.as_ref().is_ok_and(|&n| n > 0) => {
            let mode = shown("network", &fields["network"]);
            let choice = &fields["utilities"];
            #[cfg(brush_shell)]
            {
                let (shell, choice) = if super::shell::login_shell()? == "/bin/brush" {
                    ("brush", choice.as_str())
                } else {
                    ("sh", "busybox")
                };
                r.line(
                    true,
                    &format!("Session  network={mode}  utilities={choice}  shell={shell}"),
                    &format!("Сеанс  сеть={mode}  команды={choice}  оболочка={shell}"),
                );
            }
            #[cfg(not(brush_shell))]
            r.line(
                true,
                &format!("Installer settings  network={mode}  shell={choice}"),
                &format!("Выбор при установке  сеть={mode}  команды={choice}"),
            );
        }
        _ => r.line(
            false,
            "Check installer settings with nixith system",
            "Проверьте настройки через nixith system",
        ),
    }
    match count {
        Ok(n) => r.line(
            true,
            &format!("uutils links  {n}"),
            &format!("Ссылки на команды uutils  {n}"),
        ),
        Err(_) => r.line(
            false,
            "Check the uutils plan and links",
            "Проверьте план и ссылки uutils",
        ),
    }
    match audit(policy) {
        Access::Simulation => r.line(
            true,
            "doas-rs simulation  Rust + Rattle agree",
            "Симуляция doas-rs  Rust и Rattle согласны",
        ),
        Access::RulesOnly => r.line(
            true,
            "doas-rs rules valid  (build without Rattle audit)",
            "Правила doas-rs приняты  (сборка без сверки с Rattle)",
        ),
        Access::Disabled => r.line(
            true,
            "Access simulator disabled in project",
            "Симулятор отключён в проекте",
        ),
        Access::AccountMismatch => r.line(
            false,
            "Account differs from access rules. Try doas-rs example-self",
            "Имя и правила различаются. Пример — doas-rs example-self",
        ),
        Access::Unavailable => r.line(
            false,
            "Cannot verify access rules. Check doas-rs --help",
            "Сверка правил не удалась. Проверьте doas-rs --help",
        ),
    }
    if Path::new("/run/safe-profile").try_exists().unwrap_or(true) {
        r.line(
            false,
            "Recovery boot. Checking temporary generations only",
            "Режим восстановления. Проверяются временные поколения",
        );
    }
    r.check(
        draft().is_ok(),
        "Nonempty profile.nith with expected permissions",
        "Файл profile.nith непустой, права проверены",
    );
    match profile::check() {
        Ok(profile::Status::Selected(pair)) => {
            let ids = format!("nit {}  ninit {}", pair.packages, pair.graph);
            r.line(
                true,
                &format!("Journal matches selections  {ids}"),
                &format!("Поколения совпали с журналом  {ids}"),
            );
        }
        Ok(profile::Status::Busy) => r.line(
            false,
            "Profile is changing. Retry shortly",
            "Профиль меняется. Повторите проверку позже",
        ),
        Ok(profile::Status::Pending) => r.line(
            false,
            "Interrupted change. See nixith status before nixith recover",
            "Изменение прервано. Проверьте nixith status до nixith recover",
        ),
        Ok(profile::Status::Conflict) => r.line(
            false,
            "Selections conflict with journal. Inspect nixith status",
            "Поколения расходятся с журналом. Проверьте nixith status",
        ),
        Err(_) => r.line(
            false,
            "Cannot read profile state. Inspect nixith status",
            "Состояние профиля недоступно. Проверьте nixith status",
        ),
    }
    reportln!(
        "{}",
        r.choose(
            "For package contents run nit verify.",
            "Содержимое пакетов проверяет nit verify."
        )
    );
    require(
        !r.failed,
        r.choose(
            "review lines marked [!!]",
            "проверьте строки с пометкой [!!]",
        ),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_plain_client_without_a_checker_can_skip_the_audit() {
        let plain = "doas-rs [--plan FILE --passwd FILE] check\n";
        let audited = format!("{plain}doas-rs audit-self [[--nith] FILE]\n");
        assert_eq!(checker_mode(false, plain.as_bytes()), Some("check"));
        assert_eq!(checker_mode(true, audited.as_bytes()), Some("audit-self"));
        assert_eq!(checker_mode(true, plain.as_bytes()), None);
        assert_eq!(checker_mode(false, audited.as_bytes()), None);
        assert_eq!(checker_mode(false, b"unexpected\n"), None);
        assert_eq!(checker_mode(true, b"doas-rs audit-self x\n"), None);
    }
}
