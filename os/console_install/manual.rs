//! Independent live-shell commands. Nothing selects a disk at startup.
//! Only the verified final EFI write authorizes a VM snapshot.
use super::*;
use std::io::ErrorKind;

const ROOT: &str = "/run/arven-install";
const ACCOUNT: &str = "/run/arven-install/account";
const CONFIG: &str = "/run/install.rune";
const TARGET: &str = "/run/arven-install/target";
const PHASE: &str = "/run/arven-install/phase";
const PENDING: &str = "/run/arven-install/pending";

const HELP: &str = "\
arven-install disks | check | status
arven-install passwd USER [DISPLAY_NAME]
arven-install partition /dev/DISK
arven-install encrypt | mkfs | mount | configure | boot
Run guide en or guide ru for the complete procedure.";

#[derive(Debug, Copy, Clone, PartialEq, Eq)]
enum Step {
    Account,
    Partition,
    Encrypt,
    Mkfs,
    Mount,
    Configure,
    Boot,
    Complete,
}

impl Step {
    fn name(self) -> &'static str {
        match self {
            Self::Account => "passwd",
            Self::Partition => "partition",
            Self::Encrypt => "encrypt",
            Self::Mkfs => "mkfs",
            Self::Mount => "mount",
            Self::Configure => "configure",
            Self::Boot => "boot",
            Self::Complete => "off",
        }
    }

    fn parse(text: &str) -> io::Result<Self> {
        [
            Self::Account, Self::Partition, Self::Encrypt, Self::Mkfs,
            Self::Mount, Self::Configure, Self::Boot, Self::Complete,
        ]
        .into_iter()
        .find(|step| step.name() == text)
        .ok_or_else(|| Error::other("invalid installation state"))
    }

    fn current() -> io::Result<Self> {
        if Path::new(PENDING).try_exists()? {
            return Err(Error::other(
                "Interrupted disk operation. Stop with off and inspect the disk before trying again.",
            ));
        }
        match private(PHASE) {
            Ok(text) => Self::parse(&text),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(Self::Account),
            Err(error) => Err(error),
        }
    }

    fn hint(self) -> String {
        match self {
            Self::Account => "arven-install passwd USER".into(),
            Self::Partition => "arven-install partition /dev/DISK".into(),
            Self::Complete => "off".into(),
            step => format!("arven-install {}", step.name()),
        }
    }

    // A failed disk operation must never cause an automatic second format.
    // Password prompts, preflight checks and cancellation happen before this.
    fn change(self, op: impl FnOnce() -> io::Result<()>) -> io::Result<()> {
        create(PENDING, self.name())?;
        op()?;
        fs::rename(PENDING, PHASE)
    }
}

fn account() -> io::Result<(String, String, String)> {
    let raw = private_bounded(ACCOUNT, 512)?;
    let parts: Vec<_> = raw.split('\n').collect();
    let [user, display, hash] = parts.as_slice() else {
        return Err(Error::other("invalid account record"));
    };
    if !choices::valid_user(user) || !choices::valid_display(display) || !hash.starts_with("$argon2id$") {
        return Err(Error::other("invalid login details"));
    }
    Ok((user.to_string(), display.to_string(), hash.to_string()))
}

fn config(user: &str, display: &str) -> io::Result<Settings> {
    let source = private_bounded(CONFIG, 16384)
        .map_err(|_| Error::other("expected a private /run/install.rune file of at most 16 KiB"))?;
    manual_config::parse(&source, user, display, &settings::zones()?)
}

fn describe(s: &Settings) {
    println!("{}@{}   {}   {}   {}", s.user, s.host, s.desktop, s.zone, s.locale);
    println!("Keyboard {}   Network {}   Brush + {}", s.keyboard,
        if s.network { "dhcp" } else if s.ipv4.is_empty() { "manual" } else { "static" },
        if s.utilities { "uutils" } else { "BusyBox" });
    println!("First login extras   {}", defaults::personal(s.extras));
}

fn disks() -> io::Result<()> {
    println!("Device             MiB   Eligibility (contents checked before partitioning)");
    for item in device::inventory()? {
        let size = item.size.map_or("?".to_owned(), |size| (size >> 20).to_string());
        let status = match item.skipped {
            None => "candidate".to_owned(),
            Some(reason) => format!("excluded ({reason:?})"),
        };
        println!("/dev/{:<11} {:>5}   {}", item.name, size, status);
    }
    Ok(())
}

fn select(path: &str, disks: Vec<Disk>) -> io::Result<Disk> {
    disks
        .into_iter()
        .find(|d| path.strip_prefix("/dev/") == Some(d.name.as_str()))
        .ok_or_else(|| Error::other("expected an eligible whole disk from arven-install disks"))
}

fn target() -> io::Result<(Disk, Layout, Id)> {
    let record = private(TARGET)?;
    let (id, binding) = record
        .split_once('\n')
        .ok_or_else(|| Error::other("invalid disk selection"))?;
    let id = boot_id(&format!("nixith.id={id}"))?;
    let disk = Disk::list(false)?
        .into_iter()
        .find(|d| d.binding() == binding)
        .ok_or_else(|| Error::other("selected disk changed, missing or busy"))?;
    let gpt = plan(disk.size, id)?;
    disk.matches(&gpt)?;
    Ok((disk, gpt, id))
}

fn partition(path: &str) -> io::Result<()> {
    let (user, display, _) = account()?;
    describe(&config(&user, &display)?);
    let disk = select(path, Disk::list(true)?)?;
    let id = new_id()?;
    let gpt = plan(disk.size, id)?;
    // Fail before writing a table if the embedded boot partition is invalid.
    drop(personalized_esp(&gpt, id)?);
    println!("{}   {} MiB   {} {}", path, disk.size >> 20, disk.model, disk.serial);
    println!("GPT   {} MiB EFI   {} MiB LUKS2 + ext4", gpt.esp_size >> 20, gpt.data_size >> 20);
    println!("Use only an empty virtual disk. Writing the GPT changes this disk.");
    let confirmation = format!("partition {}", disk.name);
    if ask(&format!("Type '{confirmation}' to write the GPT, Enter to cancel: "))? != confirmation {
        return Err(Error::other("Cancelled. No changes made."));
    }
    println!("Checking the entire disk for existing data...");
    let file = disk.blank(|_| Ok(()))?;
    Step::Encrypt.change(|| {
        create(TARGET, &format!("{}\n{}", hex(id), disk.binding()))?;
        disk.partition(file, &gpt)
    })?;
    println!("GPT verified.");
    Ok(())
}

fn mounted(disk: &Disk, gpt: &Layout, id: Id) -> io::Result<()> {
    let (_, file) = disk.mapped(gpt, &luks::identifier(id))?;
    if fs::symlink_metadata(STATE)?.dev() != file.metadata()?.rdev() {
        return Err(Error::other("the selected volume is not mounted at /state"));
    }
    verify_ext4(&file, id)
}

fn prepare_account(user: &str, display: &str) -> io::Result<()> {
    config(user, display)?;
    println!("Set a login password for {user} (10 to 128 bytes). Input is hidden.");
    let hash = secret::setup().map_err(Error::other)?;
    let next = "/run/arven-install/account.new";
    create(next, &format!("{user}\n{display}\n{hash}"))?;
    fs::rename(next, ACCOUNT)?;
    Step::Partition.change(|| Ok(()))?;
    println!("Login prepared.");
    Ok(())
}

fn perform(step: Step) -> io::Result<()> {
    let (disk, gpt, id) = target()?;
    let (user, display, hash) = account()?;
    match step {
        Step::Encrypt => {
            println!("Use a separate disk passphrase (16 to 128 printable ASCII characters).");
            let pass = secret::new_disk(&hash).map_err(Error::other)?;
            Step::Mkfs.change(|| luks::format(&disk, &gpt, id, pass))?;
            println!("LUKS2 opened.");
        }
        Step::Mkfs => {
            Step::Mount.change(|| format_data(&disk, &gpt, id))?;
            println!("ext4 verified.");
        }
        Step::Mount => {
            Step::Configure.change(|| mount(&disk, &gpt, id))?;
            println!("Mounted /state.");
        }
        Step::Configure => {
            let options = config(&user, &display)?;
            mounted(&disk, &gpt, id)?;
            describe(&options);
            Step::Boot.change(|| save_state(id, &hash, &options))?;
            println!("Configuration saved.");
        }
        Step::Boot => {
            // Verify the mounted filesystem and account before publishing EFI.
            mounted(&disk, &gpt, id)?;
            if private("/state/identity")? != hex(id)
                || private("/state/password")? != hash
                || Settings::load()? != config(&user, &display)?
            {
                return Err(Error::other("installed settings changed after configure"));
            }
            let esp = personalized_esp(&gpt, id)?;
            Step::Complete.change(|| {
                unmount()?;
                luks::close()?;
                disk.install_esp(&gpt, &esp)?;
                disk.matches(&gpt)?;
                fs::remove_file(ACCOUNT)?;
                create("/run/nx-save", "")
            })?;
            println!("Installation complete. EFI verified. Use off to shut down.");
        }
        _ => return Err(Error::other("unexpected installation step")),
    }
    Ok(())
}

fn check(step: Step) -> io::Result<()> {
    let options = if matches!(step, Step::Account | Step::Complete) {
        config("demo", "")?
    } else {
        let (user, display, _) = account()?;
        config(&user, &display)?
    };
    describe(&options);
    println!("Valid Rune configuration.");
    Ok(())
}

fn execute(args: &[String]) -> io::Result<()> {
    let Some((cmd, args)) = args.split_first() else {
        println!("{HELP}");
        return Ok(());
    };
    match (cmd.as_str(), args) {
        ("--help" | "help", []) => {
            println!("{HELP}");
            return Ok(());
        }
        ("disks", []) => return disks(),
        _ => {}
    }
    // Directory flock also releases if a foreground invocation is killed.
    let lock = File::open(ROOT)?;
    lock.try_lock().map_err(|_| Error::other("another installation command is running"))?;
    let step = Step::current()?;
    match (cmd.as_str(), args) {
        ("check", []) if step != Step::Complete => check(step),
        ("status", []) => {
            if !matches!(step, Step::Account | Step::Partition) {
                let (disk, _, _) = target()?;
                println!("/dev/{}   {} MiB", disk.name, disk.size >> 20);
            }
            println!("Next command   {}", step.hint());
            Ok(())
        }
        ("passwd", [user]) if matches!(step, Step::Account | Step::Partition) => {
            prepare_account(user, "")
        }
        ("passwd", [user, display]) if matches!(step, Step::Account | Step::Partition) => {
            prepare_account(user, display)
        }
        ("partition", [path]) if step == Step::Partition => partition(path),
        ("encrypt" | "mkfs" | "mount" | "configure" | "boot", []) if cmd == step.name() => {
            perform(step)
        }
        _ => Err(Error::other(format!("Unexpected command or arguments. Next command   {}", step.hint()))),
    }
}

pub(super) fn run() -> io::Result<()> {
    let args = std::env::args_os().skip(1)
        .map(|arg| arg.into_string().map_err(|_| Error::other("expected UTF-8 arguments")))
        .collect::<io::Result<Vec<_>>>()?;
    execute(&args)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_known_steps_are_accepted() {
        for step in [Step::Account, Step::Partition, Step::Encrypt, Step::Mkfs,
                     Step::Mount, Step::Configure, Step::Boot, Step::Complete] {
            assert_eq!(Step::parse(step.name()).unwrap(), step);
        }
        for name in ["", "partition ", "boot\n", "install", "mkfs /dev/vda"] {
            assert!(Step::parse(name).is_err());
        }
    }

    #[test]
    fn missing_candidates_never_resolve_to_a_path() {
        for name in ["/dev/vda", "/dev/../dev/vda", "vda", "/tmp/disk", ""] {
            assert!(select(name, vec![]).is_err());
        }
    }
}
