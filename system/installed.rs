//! Workstation inspection and private copies for the installed UID 1000 client.
//! Only explicit staging or a confirmed picker edit can rewrite the draft.
//! System settings, journals and running selections are read-only here.
#[path = "doctor.rs"]
mod doctor;
#[path = "installed_packages.rs"]
mod personal;
pub(super) use personal::choose_packages;
use personal::Mode;
#[path = "installed_save.rs"]
mod save;
#[path = "installed_shell.rs"]
mod shell;
use super::{bytes, defaults, require, Draft};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io;
use std::path::Path;
use std::process::{Command, Stdio};

pub(super) const ENTRY: &str = "/etc/nixith/system/next.nith";
const SESSION: &str = "/run/nixith-settings";
const FIELDS: [&str; 10] = [
    "hostname",
    "desktop",
    "language",
    "locale",
    "timezone",
    "keyboard",
    "network",
    "utilities",
    "shell",
    "personal",
];
type Values = BTreeMap<&'static str, String>;

fn text(path: &Path) -> io::Result<String> {
    String::from_utf8(bytes(path)?).map_err(io::Error::other)
}

fn optional(path: &Path) -> io::Result<Option<String>> {
    match text(path) {
        Ok(value) => Ok(Some(value)),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error),
    }
}

fn compile(args: &[&str]) -> io::Result<()> {
    // All output remains private. Even diagnostics for arbitrary input may
    // contain terminal controls or private arguments supplied by the author.
    let result = Command::new("/bin/nith")
        .args(args)
        .env_clear()
        .env("PATH", "/bin")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()?;
    require(
        result.success(),
        "Nith rejected the project. Check it with nith check FILE.",
    )
}

fn choices(raw: &str, zones: &[String]) -> io::Result<Values> {
    let end = raw.find("\nexec\t").map_or(raw.len(), |i| i + 1);
    let parsed = defaults::parse(&raw[..end], zones)?;
    let mut fields = Values::from([
        ("hostname", parsed.host.into()),
        ("desktop", parsed.desktop.into()),
    ]);
    for key in defaults::KEYS {
        fields.insert(
            key,
            parsed.setup.get(key).copied().unwrap_or("(wizard)").into(),
        );
    }
    Ok(fields)
}

fn session_line(root: &Path, key: &str) -> io::Result<String> {
    let raw = text(&root.join(key))?;
    let value = raw.strip_suffix('\n').unwrap_or("");
    require(
        !value.is_empty()
            && value.len() <= 64
            && value
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-+_,./".contains(&b)),
        "invalid public session setting",
    )?;
    Ok(value.into())
}

fn active_network(root: &Path) -> io::Result<String> {
    let manual = root.join("no-dhcp").try_exists()?;
    if let Some(raw) = optional(&root.join("ipv4"))? {
        let address = raw.strip_suffix('\n').unwrap_or("");
        require(
            !manual && crate::ipv4::valid(address),
            "invalid static IPv4 session settings",
        )?;
        Ok(format!("static {address}"))
    } else {
        Ok(if manual { "manual" } else { "dhcp" }.into())
    }
}

// Address, route and resolver may be private. Even a direct comparison
// between two projects only reports whether the static values changed.
fn shown<'a>(key: &str, value: &'a str) -> &'a str {
    if key == "network" && value.starts_with("static ") {
        "static"
    } else {
        value
    }
}

fn active(root: &Path) -> io::Result<Values> {
    let mut fields = Values::new();
    for key in FIELDS {
        let value = match key {
            "network" => active_network(root)?,
            "utilities" => {
                let value = session_line(root, "utilities")?;
                require(
                    matches!(value.as_str(), "uutils" | "busybox"),
                    "invalid shell utilities setting",
                )?;
                value
            }
            // Report the installed login shell even during recovery. The safe
            // session always uses sh and must not rewrite future logins.
            "shell" => if cfg!(brush_shell) {
                "brush"
            } else {
                "busybox"
            }
            .into(),
            "personal" => match root.join("personal").try_exists()? {
                false => "(wizard)".into(),
                true => {
                    let value = session_line(root, "personal")?;
                    require(
                        value == "iso" || defaults::personal_mask(&value).is_some(),
                        "invalid first-login selection",
                    )?;
                    value
                }
            },
            "hostname" => session_line(root, "host")?,
            "timezone" => session_line(root, "zone")?,
            name => session_line(root, name)?,
        };
        fields.insert(key, value);
    }
    Ok(fields)
}

fn selected(plan: &str, catalog: &str) -> io::Result<BTreeSet<String>> {
    let mut lines = plan.lines();
    require(lines.next() == Some("nith-uutils-1"), "invalid uutils plan")?;
    let mut commands = BTreeSet::new();
    for line in lines {
        let name = line.strip_prefix("command\t").unwrap_or("");
        require(
            !name.is_empty()
                && catalog.lines().any(|key| key == name)
                && commands.insert(name.to_string()),
            "unsupported Workstation uutils command",
        )?;
    }
    Ok(commands)
}

fn check_utilities(values: &Values, tools: &BTreeSet<String>) -> io::Result<()> {
    require(
        values["utilities"] != "uutils" || !tools.is_empty(),
        "setup.utilities = uutils requires a nonempty system.uutils selection",
    )
}

fn rules(plan: Option<String>) -> io::Result<Option<String>> {
    match plan.as_deref() {
        None | Some("nith-access-1\tnone\t0\n") => Ok(None),
        Some(raw) if raw.starts_with("nith-access-1\tdoas-rs\t") => Ok(plan),
        _ => Err(io::Error::other(
            "only the doas-rs simulator is available on Workstation",
        )),
    }
}

fn access_label(policy: &Option<String>) -> String {
    match policy {
        Some(plan) => format!("doas-rs simulator ({} rules)", plan.lines().skip(1).count()),
        None => "disabled".into(),
    }
}

fn only(dir: &Path, allowed: &[&str]) -> io::Result<()> {
    for entry in fs::read_dir(dir)? {
        let name = entry?.file_name();
        require(
            name.to_str().is_some_and(|s| allowed.contains(&s)),
            "unexpected system file",
        )?;
    }
    Ok(())
}

fn zones() -> io::Result<Vec<String>> {
    Ok(text(Path::new("/usr/share/zoneinfo/zones"))?
        .lines()
        .map(String::from)
        .collect())
}

#[derive(Clone, Default, PartialEq, Eq)]
struct Project {
    values: Values,
    tools: BTreeSet<String>,
    tools_declared: bool,
    access_declared: bool,
    access: Option<String>,
    accounts: BTreeSet<&'static str>,
}

impl Project {
    fn load(file: &str, out: &Path, graph: &Path, baseline: bool) -> io::Result<Self> {
        let path = out
            .to_str()
            .ok_or_else(|| io::Error::other("invalid temporary path"))?;
        compile(&["system", "--no-packages", file, path])?;
        let values = choices(&text(&out.join("settings"))?, &zones()?)?;
        for name in ["plan", "dispatch"] {
            require(
                bytes(&out.join("services").join(name))? == bytes(&graph.join(name))?,
                "Workstation requires the original ninit service graph",
            )?;
        }
        let etc = out.join("etc");
        only(&etc, &["passwd", "group", "hostname", "nixith"])?;
        let mut accounts = BTreeSet::new();
        for (name, expected) in [
            ("passwd", include_str!("../configs/console/etc/passwd")),
            ("group", include_str!("../configs/console/etc/group")),
        ] {
            if let Some(data) = optional(&etc.join(name))? {
                require(
                    data == expected,
                    "Workstation requires the standard account templates",
                )?;
                accounts.insert(name);
            }
        }
        let sub = etc.join("nixith");
        if sub.try_exists()? {
            only(&sub, &["access.plan", "uutils.plan"])?;
        }
        let proposed = optional(&sub.join("access.plan"))?;
        let access_declared = proposed.is_some();
        let access = rules(proposed)?;
        let plan = optional(&sub.join("uutils.plan"))?;
        let catalog = text(Path::new("/etc/nixith/uutils.available"))?;
        let tools = selected(plan.as_deref().unwrap_or("nith-uutils-1\n"), &catalog)?;
        check_utilities(&values, &tools)?;
        if baseline {
            require(
                access == optional(Path::new("/etc/nixith/access.plan"))?
                    && plan == optional(Path::new("/etc/nixith/uutils.plan"))?,
                "installed plans differ from the system project",
            )?;
        }
        Ok(Self {
            values,
            tools,
            tools_declared: plan.is_some(),
            access_declared,
            access,
            accounts,
        })
    }

    fn installed(&self, root: &Path) -> io::Result<Self> {
        // Only the original wizard choices are overlaid. Never infer the
        // first-login selection from a user's current package generation.
        let mut values = active(root)?;
        if self.values["shell"] == "(wizard)" {
            // Old images did not carry a shell declaration. Preserve this
            // omission on export, including explicit legacy BusyBox kits.
            values.insert("shell", "(wizard)".into());
        } else {
            require(
                self.values["shell"] == values["shell"],
                "installed login shell mismatch",
            )?;
        }
        require(
            (self.values["personal"] == "(wizard)") == (values["personal"] == "(wizard)"),
            "missing or unexpected installer package selection",
        )?;
        Ok(Self {
            values,
            ..self.clone()
        })
    }

    fn changes(&self, new: &Self) -> Vec<String> {
        let mut lines = Vec::new();
        for key in FIELDS {
            if self.values[key] != new.values[key] {
                let left = shown(key, &self.values[key]);
                let right = shown(key, &new.values[key]);
                if left == right {
                    lines.push("~ network  static IPv4 settings changed".into());
                } else {
                    lines.push(format!("~ {key}  {left} -> {right}"));
                }
            }
        }
        for (sign, left, right) in [("-", self, new), ("+", new, self)] {
            for name in left.tools.difference(&right.tools) {
                lines.push(format!("{sign} uutils  {name}"));
            }
            for name in left.accounts.difference(&right.accounts) {
                lines.push(format!("{sign} account template  {name}"));
            }
        }
        if self.tools == new.tools && self.tools_declared != new.tools_declared {
            let sign = if new.tools_declared { '+' } else { '-' };
            lines.push(format!("{sign} uutils  empty selection"));
        }
        if self.access == new.access && self.access_declared != new.access_declared {
            let sign = if new.access_declared { '+' } else { '-' };
            lines.push(format!("{sign} access  explicit none"));
        }
        if self.access != new.access {
            let from = access_label(&self.access);
            let to = access_label(&new.access);
            if from == to {
                lines.push(format!("~ access  rules changed in {from}"));
            } else {
                lines.push(format!("~ access  {from} -> {to}"));
            }
        }
        lines
    }

    fn show(&self) -> io::Result<()> {
        let root = Path::new(SESSION);
        let user = session_line(root, "user")?;
        let current = self.installed(root)?.values;
        let busybox = Path::new("/run/safe-profile").try_exists()?
            || Path::new("/run/nx-busybox").try_exists()?
            || self.tools.is_empty();
        reportln!("System    {ENTRY}");
        reportln!("Session   {user} (UID 1000)    PID 1 ninit");
        reportln!("{:12} {:24} Installed", "Setting", "Image default");
        for key in FIELDS {
            let value = &self.values[key];
            if matches!(key, "personal" | "shell") && value == "(wizard)" {
                continue;
            }
            reportln!(
                "{key:12} {:24} {}",
                shown(key, value),
                shown(key, &current[key])
            );
        }
        let backend = if busybox {
            "BusyBox selected"
        } else {
            "enabled"
        };
        reportln!(
            "uutils    {} commands in image, {backend}",
            self.tools.len()
        );
        reportln!("Access    {}", access_label(&self.access));
        if self.access.is_some() && user != "demo" {
            reportln!("Login differs from demo. Check rules with doas-rs check.");
        }
        reportln!("Verified the project against the packaged graph and plans.");
        Ok(())
    }
}

#[derive(Debug, PartialEq, Eq)]
enum Origin<'a> {
    Image,
    Installed,
    File(&'a str),
}

#[derive(Debug, PartialEq, Eq)]
enum Request<'a> {
    Show,
    Source,
    Doctor(bool),
    Save(&'a str, save::Mode),
    Plan(Origin<'a>, &'a str),
    Shell(&'a str),
    Tools(&'a str, Option<(&'a str, bool)>),
    Packages(Mode, &'a str),
}

fn parse(args: &[String]) -> io::Result<Request<'_>> {
    let path = |arg: &str| !arg.is_empty() && !arg.starts_with('-');
    Ok(match args {
        [] => Request::Show,
        [action] if action == "source" => Request::Source,
        [action] if action == "doctor" => Request::Doctor(false),
        [action, flag] if action == "doctor" && flag == "--ru" => Request::Doctor(true),
        [action, label] if action == "save" && path(label) => Request::Save(label, save::Mode::Image),
        [action, option, label] if action == "save" && option == "--installed" && path(label) => {
            Request::Save(label, save::Mode::Installed)
        }
        [action, option, label] if action == "save" && option == "--draft" && path(label) => {
            Request::Save(label, save::Mode::Draft)
        }
        [action, mode, flag, label] if action == "save" && flag == "--include-ipv4" && path(label)
            && matches!(mode.as_str(), "--installed" | "--draft") => {
            Request::Save(label, if mode == "--draft" { save::Mode::DraftIpv4 } else { save::Mode::InstalledIpv4 })
        }
        [action, mode, scope, label] if action == "save" && mode == "--draft" && scope == "--all" && path(label) => {
            Request::Save(label, save::Mode::DraftAll)
        }
        [action, mode, scope, flag, label] if action == "save" && mode == "--draft" && scope == "--all"
            && flag == "--include-ipv4" && path(label) => {
            Request::Save(label, save::Mode::DraftAllIpv4)
        }
        [action, file] if action == "shell" && path(file) => Request::Shell(file),
        [action, file] if action == "tools" && path(file) => Request::Tools(file, None),
        [action, flag, file, label] if action == "tools" && flag == "--use-image"
            && path(file) && path(label) => Request::Tools(file, Some((label, false))),
        [action, flag, file, consent, label] if action == "tools" && flag == "--use-image"
            && path(file) && consent == "--include-ipv4" && path(label) => Request::Tools(file, Some((label, true))),
        [action, file] if action == "packages" && path(file) => Request::Packages(Mode::Preset, file),
        [action, flag, file] if action == "packages" && flag == "--draft" && path(file) => {
            Request::Packages(Mode::Draft, file)
        }
        [action, flag, file] if action == "packages" && flag == "--stage" && path(file) => {
            Request::Packages(Mode::Stage, file)
        }
        [action, flag, scope, file] if action == "packages" && scope == "--all" && path(file)
            && matches!(flag.as_str(), "--draft" | "--stage") => {
            Request::Packages(if flag == "--draft" { Mode::DraftAll } else { Mode::StageAll }, file)
        }
        [action, file] if action == "plan" && path(file) => Request::Plan(Origin::Image, file),
        [action, flag, file] if action == "plan" && flag == "--installed" && path(file) => {
            Request::Plan(Origin::Installed, file)
        }
        [action, old, new] if action == "diff" && path(old) && path(new) => {
            Request::Plan(Origin::File(old), new)
        }
        _ => return Err(io::Error::other(
            "try nixith system [source | doctor [--ru] | plan [--installed] FILE | diff OLD NEW | shell FILE | tools FILE | tools --use-image FILE [--include-ipv4] NAME | packages [--draft|--stage [--all]] FILE | save [--installed|--draft [--all]] [--include-ipv4] NAME]",
        )),
    })
}

// Only the installer preset selects the immutable draft. Package names and
// project paths never become executable commands or nit options.
fn package_source(value: &str) -> io::Result<String> {
    match defaults::personal_mask(value) {
        Some(0) => Ok("/etc/nixith/user/profile.nith".into()),
        Some(mask) => Ok(format!("/etc/nixith/first-extras/{mask}.nith")),
        None => Err(io::Error::other(
            "set setup.personal to an explicit list of first-login packages",
        )),
    }
}

fn packages(project: &Project, draft: &Draft, mode: Mode) -> io::Result<()> {
    let selection = &project.values["personal"];
    let source = package_source(selection)?;
    require(super::managed(), super::GUARD)?;
    super::context::check_session()?;
    let root = Path::new(super::ROOT);
    super::lock_profile(root)?;
    super::require_idle(&super::Journal::read(root)?)?;
    if mode != Mode::Preset {
        return personal::merge(selection, mode);
    }
    fs::write(draft.0.join(super::ENTRY), bytes(Path::new(&source))?)?;
    fs::write(
        draft.0.join("catalog.lock"),
        bytes(Path::new(super::CATALOG))?,
    )?;
    super::context::compile(draft)?;
    let delta = super::nit(&["plan", &draft.path("export/nit.lock")])?;
    reportln!("First-login extras  {selection}");
    if delta.is_empty() {
        reportln!("No changes to the current package selection.");
    } else {
        report!("{delta}");
    }
    reportln!("Preview only. System and personal profile unchanged.");
    Ok(())
}

pub(super) fn run(args: &[String]) -> io::Result<()> {
    let request = parse(args)?;
    // Recovery may need a report even when the image project is unavailable.
    if let Request::Doctor(russian) = request {
        return doctor::run(russian);
    }
    require(
        Path::new(ENTRY).is_file(),
        "this image has no Workstation project",
    )?;
    if request == Request::Source {
        reportln!("{ENTRY}");
        return Ok(());
    }
    let draft = Draft::create(Path::new("/tmp"))?;
    compile(&["compile", "/etc/nixith/console.nith", &draft.path("units")])?;
    let graph = draft.0.join("units");
    let base = Project::load(ENTRY, &draft.0.join("base"), &graph, true)?;
    let candidate = |file, name| Project::load(file, &draft.0.join(name), &graph, false);
    match request {
        Request::Source | Request::Doctor(_) => unreachable!(),
        Request::Show => base.show(),
        Request::Save(label, mode) => save::project(&base, label, mode, &draft),
        Request::Plan(origin, file) => {
            let (before, empty) = match origin {
                Origin::Image => (base, "No changes to the image configuration."),
                Origin::Installed => (
                    base.installed(Path::new(SESSION))?,
                    "No changes to the installed configuration.",
                ),
                Origin::File(old) => (
                    candidate(old, "before")?,
                    "No changes between the two projects.",
                ),
            };
            let next = candidate(file, "next")?;
            let changes = before.changes(&next);
            if changes.is_empty() {
                reportln!("{empty}");
            }
            for line in changes {
                reportln!("{line}");
            }
            reportln!("Preview only. System and personal profile unchanged.");
            Ok(())
        }
        Request::Tools(file, dest) => save::tools(&base, file, dest, &draft),
        Request::Packages(mode, file) => packages(&candidate(file, "next")?, &draft, mode),
        Request::Shell(file) => {
            let next = candidate(file, "next")?;
            let status = shell::start(&base, &next, &draft)?;
            // Drop removes the temporary command directory before forwarding
            // the shell's status, including failures from noninteractive use.
            drop(draft);
            if !status.success() {
                std::process::exit(shell::exit_code(status));
            }
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn distinguish_installed_and_file_baselines() {
        let names = |words: &str| {
            words
                .split_whitespace()
                .map(str::to_string)
                .collect::<Vec<_>>()
        };
        assert_eq!(parse(&names("doctor")).unwrap(), Request::Doctor(false));
        assert_eq!(parse(&names("doctor --ru")).unwrap(), Request::Doctor(true));
        for bad in [
            "doctor --ru --ru",
            "doctor path",
            "doctor --fix",
            "--ru doctor",
        ] {
            assert!(parse(&names(bad)).is_err());
        }
        assert_eq!(
            parse(&names("plan p")).unwrap(),
            Request::Plan(Origin::Image, "p")
        );
        assert_eq!(
            parse(&names("plan --installed p")).unwrap(),
            Request::Plan(Origin::Installed, "p")
        );
        assert_eq!(
            parse(&names("diff a b")).unwrap(),
            Request::Plan(Origin::File("a"), "b")
        );
        assert_eq!(parse(&names("shell p")).unwrap(), Request::Shell("p"));
        assert_eq!(parse(&names("tools p")).unwrap(), Request::Tools("p", None));
        assert_eq!(
            parse(&names("tools --use-image p next")).unwrap(),
            Request::Tools("p", Some(("next", false)))
        );
        assert_eq!(
            parse(&names("tools --use-image p --include-ipv4 next")).unwrap(),
            Request::Tools("p", Some(("next", true)))
        );
        for (command, mode) in [
            ("packages p", Mode::Preset),
            ("packages --draft p", Mode::Draft),
            ("packages --stage p", Mode::Stage),
            ("packages --draft --all p", Mode::DraftAll),
            ("packages --stage --all p", Mode::StageAll),
        ] {
            assert_eq!(
                parse(&names(command)).unwrap(),
                Request::Packages(mode, "p")
            );
        }
        for (command, mode) in [
            ("save my-copy", save::Mode::Image),
            ("save --installed my-copy", save::Mode::Installed),
            ("save --draft my-copy", save::Mode::Draft),
            ("save --draft --all my-copy", save::Mode::DraftAll),
            (
                "save --draft --all --include-ipv4 my-copy",
                save::Mode::DraftAllIpv4,
            ),
            ("save --draft --include-ipv4 my-copy", save::Mode::DraftIpv4),
            (
                "save --installed --include-ipv4 my-copy",
                save::Mode::InstalledIpv4,
            ),
        ] {
            assert_eq!(
                parse(&names(command)).unwrap(),
                Request::Save("my-copy", mode)
            );
        }
        for bad in [
            "tools",
            "tools --use-image",
            "tools --use-image p",
            "tools --use-image --include-ipv4 p next",
            "tools --use-image p --include-ipv4",
            "tools --use-image p --other next",
            "tools --use-image -p next",
            "tools --use-image p --include-ipv4 --label",
            "tools --use-image p next more",
            "tools p next",
            "save",
            "save --draft",
            "save --installed",
            "save --draft --installed",
            "save --installed --draft",
            "save --draft --installed p",
            "save --draft p q",
            "save --draft --all",
            "save --installed --all p",
            "save --draft --include-ipv4 --all p",
            "save --draft --all --all p",
            "packages --all p",
            "packages --stage --all",
            "packages --draft --all --stage p",
            "save --include-ipv4 p",
            "save --draft --include-ipv4",
            "save --draft --include-ipv4 --bad",
            "plan --installed",
            "plan --installed --bad",
            "diff a",
            "diff --x b",
            "diff a --bad",
            "packages",
            "packages --bad",
            "packages a b",
            "packages --stage",
            "packages --draft",
            "packages --stage --draft",
            "packages --stage --stage p",
            "packages --draft --stage p",
            "packages --stage p q",
            "packages --apply p",
            "shell --help",
            "shell a b",
            "shell a -- extra",
        ] {
            assert!(parse(&names(bad)).is_err(), "{bad}");
        }
    }

    #[test]
    fn only_fixed_first_login_sources_are_accepted() {
        for index in 0..=u8::MAX {
            let value = defaults::personal(index);
            let path = package_source(&value).unwrap();
            if index == 0 {
                assert_eq!(path, "/etc/nixith/user/profile.nith");
            } else {
                assert_eq!(path, format!("/etc/nixith/first-extras/{index}.nith"));
            }
        }
        for bad in ["(wizard)", "iso", "", "../test", "fd,fd", "fd,tree,jq"] {
            assert!(package_source(bad).is_err());
        }
    }

    fn example() -> Values {
        choices(
            "nith-system-2\nhostname\twork\ninit\tninit\ndesktop\tconsole\nsetup\ttimezone\tUTC\nexec\t/bin/net\n",
            &["UTC".into()],
        ).unwrap()
    }

    #[test]
    fn compares_setup_and_sorted_applets_without_disclosing_arguments() {
        let catalog = "arch\ncat\nid\n";
        let a = Project {
            values: example(),
            tools_declared: true,
            access_declared: true,
            tools: selected("nith-uutils-1\ncommand\tarch\ncommand\tcat\n", catalog).unwrap(),
            access: rules(Some(
                "nith-access-1\tdoas-rs\t1\ndeny\t1000\tdemo\troot\t/bin/sh\n".into(),
            ))
            .unwrap(),
            accounts: BTreeSet::from(["passwd"]),
        };
        let mut b = Project {
            values: example(),
            tools_declared: true,
            access_declared: true,
            tools: selected("nith-uutils-1\ncommand\tcat\ncommand\tid\n", catalog).unwrap(),
            access: rules(Some(
                "nith-access-1\tdoas-rs\t1\ndeny\t1000\tdemo\troot\t/bin/sh\tprivate\n".into(),
            ))
            .unwrap(),
            accounts: BTreeSet::from(["group", "passwd"]),
        };
        assert!(a.changes(&a).is_empty());
        b.values.insert("network", "manual".into());
        b.values.insert("utilities", "busybox".into());
        assert_eq!(
            a.changes(&b),
            [
                "~ network  (wizard) -> manual",
                "~ utilities  (wizard) -> busybox",
                "- uutils  arch",
                "+ uutils  id",
                "+ account template  group",
                "~ access  rules changed in doas-rs simulator (1 rules)",
            ]
        );
    }

    #[test]
    fn explicit_empty_selections_are_distinct_from_omitted_ones() {
        let absent = Project {
            values: example(),
            ..Project::default()
        };
        let empty = Project {
            values: example(),
            tools_declared: true,
            access_declared: true,
            ..Project::default()
        };
        assert_eq!(
            absent.changes(&empty),
            ["+ uutils  empty selection", "+ access  explicit none"]
        );
        assert_eq!(
            empty.changes(&absent),
            ["- uutils  empty selection", "- access  explicit none"]
        );
    }

    #[test]
    fn simulator_and_command_boundaries() {
        assert_eq!(
            rules(Some("nith-access-1\tnone\t0\n".into())).unwrap(),
            None
        );
        for policy in ["nith-access-1\tsudo-rs\t0\n", "other"] {
            assert!(rules(Some(policy.into())).is_err());
        }
        for plan in [
            "extra",
            "nith-uutils-1\ncommand\tcat\ncommand\tcat\n",
            "nith-uutils-1\ncommand\tunknown\n",
            "nith-uutils-1\ncommand\t../cat\n",
        ] {
            assert!(selected(plan, "cat\n").is_err());
        }
    }

    #[test]
    fn only_a_requested_uutils_session_requires_a_nonempty_list() {
        let mut values = example();
        let tools = BTreeSet::new();
        check_utilities(&values, &tools).unwrap();
        values.insert("utilities", "busybox".into());
        check_utilities(&values, &tools).unwrap();
        values.insert("utilities", "uutils".into());
        assert!(check_utilities(&values, &tools).is_err());
        check_utilities(&values, &BTreeSet::from(["cat".into()])).unwrap();
    }

    #[test]
    fn public_session_only_and_missing_or_unsafe_values() {
        let tmp = Draft::create(&std::env::temp_dir()).unwrap();
        let root = &tmp.0;
        assert!(active(root).is_err());
        for (key, value) in [
            ("host", "Desk"),
            ("language", "en"),
            ("locale", "en_US.UTF-8"),
            ("keyboard", "us,ru"),
            ("zone", "Europe/Moscow"),
            ("desktop", "iwc"),
        ] {
            fs::write(root.join(key), format!("{value}\n")).unwrap();
        }
        assert!(active(root).is_err());
        fs::write(root.join("utilities"), "none\n").unwrap();
        assert!(active(root).is_err());
        fs::write(root.join("utilities"), "busybox\n").unwrap();
        assert_eq!(active(root).unwrap()["utilities"], "busybox");
        fs::write(root.join("utilities"), "uutils\n").unwrap();
        let current = active(root).unwrap();
        assert_eq!(current["utilities"], "uutils");
        assert_eq!(
            current["shell"],
            if cfg!(brush_shell) {
                "brush"
            } else {
                "busybox"
            }
        );
        assert_eq!(current["hostname"], "Desk");
        assert_eq!(current["network"], "dhcp");
        fs::write(root.join("no-dhcp"), "").unwrap();
        assert_eq!(active(root).unwrap()["network"], "manual");
        let raw = "10.0.2.33/24 10.0.2.2 10.0.2.3";
        fs::write(root.join("ipv4"), format!("{raw}\n")).unwrap();
        assert!(active(root).is_err()); // mutually exclusive markers
        fs::remove_file(root.join("no-dhcp")).unwrap();
        for invalid in [raw.to_string(), format!("{raw}\n\n"), "broken\n".into()] {
            fs::write(root.join("ipv4"), invalid).unwrap();
            assert!(active(root).is_err());
        }
        fs::write(root.join("ipv4"), format!("{raw}\n")).unwrap();
        assert_eq!(active(root).unwrap()["network"], format!("static {raw}"));
        let base = Project {
            values: current,
            tools: BTreeSet::from(["cat".into()]),
            ..Project::default()
        };
        let observed = base.installed(root).unwrap();
        let mut moved = observed.clone();
        moved
            .values
            .insert("network", "static 10.0.2.42/24 10.0.2.2 10.0.2.3".into());
        assert_eq!(
            observed.changes(&moved),
            ["~ network  static IPv4 settings changed"]
        );
        assert_eq!(observed.changes(&base), vec!["~ network  static -> dhcp"]);
        assert_eq!(observed.tools, base.tools);
        let mut preset = base.clone();
        preset.values.insert("personal", "fd,jq".into());
        assert!(preset.installed(root).is_err());
        fs::write(root.join("personal"), "tree\n").unwrap();
        assert!(base.installed(root).is_err());
        let installed = preset.installed(root).unwrap();
        assert_eq!(installed.values["personal"], "tree");
        assert_eq!(
            installed.changes(&preset),
            vec!["~ network  static -> dhcp", "~ personal  tree -> fd,jq"]
        );
        for bad in ["tree,fd\n", "fd,jq,unknown\n", "jq,jq\n", "fd", "0\n"] {
            fs::write(root.join("personal"), bad).unwrap();
            assert!(active(root).is_err());
        }
        fs::remove_file(root.join("personal")).unwrap();
        for bad in ["missing-newline", "a\nb\n", "term\x1b[0m\n"] {
            fs::write(root.join("host"), bad).unwrap();
            assert!(active(root).is_err());
        }
        assert!(only(root, &["host"]).is_err());
    }
}
