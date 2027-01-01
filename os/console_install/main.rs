//! The console has two fixed roles. All device names originate in sysfs.
//! Never launch this program as a host installation utility.
mod choices;
#[cfg_attr(arven_manual, allow(dead_code))]
mod defaults;
#[cfg(arven_manual)]
mod manual;
#[cfg(arven_manual)]
mod manual_config;
#[cfg(not(arven_manual))]
mod design;
mod device;
#[cfg(not(arven_manual))]
mod inventory;
#[cfg(arven_manual)]
#[path = "drive_info.rs"]
mod inventory;
#[path = "../network/ipv4.rs"]
mod ipv4;
mod settings;
#[cfg(not(arven_manual))]
mod terminal;
#[cfg(not(arven_manual))]
mod wizard;

use choices::Settings;
mod layout;
#[cfg(workstation)]
mod luks;
mod raw_mode;
mod secret;

use device::Disk;
use layout::Layout;
use std::fs::{self, File, OpenOptions, Permissions};
use std::io::{self, BufRead, Error, IsTerminal, Write};
use std::os::unix::fs::{FileExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::Path;
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const TEMPLATE: &str = "0123456789abcdef0123456789abcdef";
const STATE: &str = "/state";
type Id = [u8; 16];

extern "C" {
    fn getrandom(buffer: *mut u8, size: usize, flags: u32) -> isize;
}

fn new_id() -> io::Result<Id> {
    let mut id = [0; 16];
    if unsafe { getrandom(id.as_mut_ptr(), id.len(), 0) } != 16 {
        return Err(Error::other("could not obtain a random disk identifier"));
    }
    id[6] = 0x40 | (id[6] & 15);
    id[8] = 0x80 | (id[8] & 63);
    Ok(id)
}

fn hex(id: Id) -> String {
    format!("{:032x}", u128::from_be_bytes(id))
}

fn data_id(mut disk: Id) -> Id {
    disk[0] ^= 0x80;
    disk
}

fn uuid(id: Id) -> String {
    let s = hex(id);
    format!(
        "{}-{}-{}-{}-{}",
        &s[..8],
        &s[8..12],
        &s[12..16],
        &s[16..20],
        &s[20..]
    )
}

fn plan(size: u64, disk: Id) -> io::Result<Layout> {
    let mut esp = disk;
    esp[0] ^= 0x40;
    layout::layout(size, disk, esp, data_id(disk)).map_err(Error::other)
}

fn boot_id(cmd: &str) -> io::Result<Id> {
    let mut keys = cmd
        .split_whitespace()
        .filter_map(|word| word.strip_prefix("nixith.id="));
    let raw = keys.next().unwrap_or("");
    if raw.len() != 32 || keys.next().is_some() || !raw.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(Error::other("missing or ambiguous disk identifier"));
    }
    let id = u128::from_str_radix(raw, 16)
        .map_err(Error::other)?
        .to_be_bytes();
    if hex(id) != raw || id[6] >> 4 != 4 || id[8] >> 6 != 2 {
        return Err(Error::other("uninitialized boot image"));
    }
    Ok(id)
}

fn patch(esp: &mut [u8], offset: usize, id: Id) -> io::Result<()> {
    let prefix = b"nixith.id=";
    if offset < prefix.len()
        || offset > esp.len().saturating_sub(32)
        || esp.get(offset - prefix.len()..offset) != Some(&prefix[..])
        || esp.get(offset..offset + 32) != Some(TEMPLATE.as_bytes())
    {
        return Err(Error::other(
            "missing disk identifier slot in the EFI template",
        ));
    }
    esp[offset..offset + 32].copy_from_slice(hex(id).as_bytes());
    Ok(())
}

fn checked(command: &mut Command, name: &str) -> io::Result<()> {
    if !command.stdin(Stdio::null()).status()?.success() {
        return Err(Error::other(format!("{name} failed")));
    }
    Ok(())
}

fn mount(disk: &Disk, gpt: &Layout, id: Id) -> io::Result<()> {
    #[cfg(not(workstation))]
    let (path, file) = disk.data(gpt)?;
    #[cfg(workstation)]
    let (path, file) = disk.mapped(gpt, &luks::identifier(id))?;
    verify_ext4(&file, id)?;
    mount_data(path, file)
}

fn verify_ext4(file: &File, id: Id) -> io::Result<()> {
    let mut sb = [0; 120];
    file.read_exact_at(&mut sb, 1024)?;
    if sb[56..58] != [0x53, 0xef] || sb[104..120] != data_id(id) {
        return Err(Error::other("unexpected data filesystem"));
    }
    Ok(())
}

fn mount_data(path: std::path::PathBuf, file: File) -> io::Result<()> {
    checked(
        Command::new("/bin/busybox")
            .args([
                "mount",
                "-t",
                "ext4",
                "-o",
                "nosuid,nodev,noexec,errors=remount-ro",
            ])
            .arg(&path)
            .arg(STATE),
        "mount data",
    )?;
    if fs::metadata(STATE)?.dev() != file.metadata()?.rdev() {
        return Err(Error::other("data mount device changed"));
    }
    Ok(())
}

fn create(path: &str, data: &str) -> io::Result<()> {
    let mut f = OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(path)?;
    f.write_all(data.as_bytes())?;
    f.sync_all()
}

fn private(path: &str) -> io::Result<String> {
    private_bounded(path, 256)
}

fn private_bounded(path: &str, max_bytes: u64) -> io::Result<String> {
    let meta = fs::symlink_metadata(path)?;
    if !meta.is_file()
        || meta.uid() != 0
        || meta.mode() & 0o777 != 0o600
        || meta.nlink() != 1
        || meta.len() > max_bytes
    {
        return Err(Error::other("invalid local account file"));
    }
    fs::read_to_string(path)
}

fn format_data(disk: &Disk, gpt: &Layout, id: Id) -> io::Result<()> {
    #[cfg(not(workstation))]
    let (path, guard) = disk.data(gpt)?;
    #[cfg(workstation)]
    let (path, guard) = disk.mapped(gpt, &luks::identifier(id))?;
    checked(
        Command::new("/bin/mkfs.ext4")
            .env("MKE2FS_CONFIG", "/etc/mke2fs.conf")
            .args([
                "-q",
                "-t",
                "ext4",
                "-b",
                "4096",
                "-m",
                "0",
                "-L",
                "NXDATA",
                "-U",
                &uuid(data_id(id)),
                "-E",
                "nodiscard,lazy_itable_init=0,lazy_journal_init=0",
            ])
            .arg(path),
        "creating the ext4 data partition",
    )?;
    verify_ext4(&guard, id)
}

fn save_state(id: Id, hash: &str, settings: &Settings) -> io::Result<()> {
    fs::set_permissions(STATE, Permissions::from_mode(0o700))?;
    create("/state/identity", &hex(id))?;
    create("/state/password", hash)?;
    settings.save()?;
    if Settings::load()? != *settings {
        return Err(Error::other("settings verification failed"));
    }
    if private("/state/identity")? != hex(id) || private("/state/password")? != hash {
        return Err(Error::other("local account verification failed"));
    }
    File::open(STATE)?.sync_all()
}

fn unmount() -> io::Result<()> {
    checked(
        Command::new("/bin/busybox").args(["umount", STATE]),
        "unmount data",
    )
}

fn ask(text: &str) -> io::Result<String> {
    print!("{text}");
    io::stdout().flush()?;
    // Consume a complete canonical tty line without retaining type-ahead
    // in the stdin buffer when switching to hidden password entry.
    let mut input = String::new();
    io::stdin().lock().read_line(&mut input)?;
    let line = input
        .strip_suffix('\n')
        .ok_or_else(|| Error::other("console closed"))?;
    Ok(line.to_owned())
}

#[cfg(not(arven_manual))]
fn install() -> io::Result<()> {
    let serial = Path::new("/etc/nixith/serial").is_file();
    let edition = wizard::Edition {
        serial,
        ascii: Path::new("/run/nx-ascii").exists(),
        uutils: Path::new("/etc/nixith/uutils").is_file(),
        template: Path::new("/etc/nixith/first-profile.nith").is_file(),
        preview: false,
        kernshuffle: fs::read_to_string("/proc/cmdline")?
            .split_whitespace()
            .any(|token| token.starts_with("kernshuffle.id=")),
    };
    let defaults = match fs::read_to_string("/etc/nixith/install.defaults") {
        Ok(text) => Some(text),
        Err(error) if error.kind() == io::ErrorKind::NotFound => None,
        Err(error) => return Err(error),
    };
    wizard::Wizard::new(edition, settings::zones()?, defaults.as_deref())?.run()
}

#[cfg(not(arven_manual))]
fn data_mib(size: u64) -> io::Result<u64> {
    Ok(plan(size, [1; 16])?.data_size >> 20)
}

fn personalized_esp(gpt: &Layout, id: Id) -> io::Result<Vec<u8>> {
    let mut esp = fs::read("/etc/nixith/esp.img")?;
    if esp.len() as u64 != gpt.esp_size {
        return Err(Error::other("invalid embedded EFI partition"));
    }
    let offset = fs::read_to_string("/etc/nixith/esp.offset")?
        .trim()
        .parse()
        .map_err(Error::other)?;
    patch(&mut esp, offset, id)?;
    Ok(esp)
}

#[cfg(not(arven_manual))]
fn install_ready(
    disk: &Disk,
    file: File,
    settings: &Settings,
    auth: wizard::Auth,
    mut stage: impl FnMut(usize),
) -> io::Result<()> {
    stage(0);
    let id = new_id()?;
    let gpt = plan(disk.size, id)?;
    let esp = personalized_esp(&gpt, id)?;
    stage(1);
    disk.partition(file, &gpt)?;
    stage(2);
    #[cfg(workstation)]
    luks::format(disk, &gpt, id, auth.pass)?;
    stage(3);
    format_data(disk, &gpt, id)?;
    mount(disk, &gpt, id)?;
    save_state(id, &auth.login, settings)?;
    unmount()?;
    #[cfg(workstation)]
    luks::close()?;
    stage(4);
    disk.install_esp(&gpt, &esp)?;
    disk.matches(&gpt)?;
    #[cfg(workstation)]
    create("/run/nx-save", "")?;
    Ok(())
}

fn session_settings(options: &Settings) -> io::Result<()> {
    if Path::new("/run/login-off").exists() {
        return Ok(());
    }
    options.activate()?;
    create("/run/nx-extras", &options.extras.to_string())?;
    create("/run/nx-draft", if options.draft { "1" } else { "0" })?;
    if !options.utilities {
        create("/run/nx-busybox", "")?;
    }
    Ok(())
}

fn find(id: Id) -> io::Result<(Disk, Layout)> {
    let start = Instant::now();
    loop {
        let mut candidates = Vec::new();
        for disk in Disk::list(false)? {
            let gpt = plan(disk.size, id)?;
            if disk.matches(&gpt).is_ok() {
                candidates.push((disk, gpt));
            }
        }
        if candidates.len() > 1 {
            return Err(Error::other("multiple copies of this system disk detected"));
        }
        if let Some(pair) = candidates.pop() {
            return Ok(pair);
        }
        if start.elapsed() >= Duration::from_secs(10) {
            return Err(Error::other("no matching Arven Linux disk or damaged GPT"));
        }
        thread::sleep(Duration::from_millis(250));
    }
}

fn change_password() -> io::Result<()> {
    let hash = match secret::setup() {
        Ok(value) => value,
        Err(e) => {
            println!("{e} The password was not changed.");
            return Ok(());
        }
    };
    // This directory is owned by root, mode 0700. A crash before the
    // rename can only leave an uncommitted file with this fixed name.
    let pending = "/state/password.next";
    if Path::new(pending).try_exists()? {
        private(pending)?;
        fs::remove_file(pending)?;
    }
    create(pending, &hash)?;
    if private(pending)? != hash {
        return Err(Error::other("could not save the new password"));
    }
    fs::rename(pending, "/state/password")?;
    File::open(STATE)?.sync_all()?;
    println!("Password changed.");
    Ok(())
}

fn login(id: Id) -> io::Result<()> {
    let (disk, gpt) = find(id)?;
    #[cfg(workstation)]
    if !luks::unlock(&disk, &gpt, id)? {
        return create("/run/login-off", "");
    }
    mount(&disk, &gpt, id)?;
    let root = fs::symlink_metadata(STATE)?;
    if !root.is_dir()
        || root.uid() != 0
        || root.mode() & 0o777 != 0o700
        || private("/state/identity")? != hex(id)
    {
        return Err(Error::other("unexpected local account storage"));
    }
    let hash = private("/state/password")?;
    let settings = Settings::load()?;
    println!(
        "\x1b[2J\x1b[H\x1b[1;36mArven Linux   /   Linux 7.4.0   /   ninit   /   {} \x1b[0m",
        disk.name
    );
    println!(
        "Local login   {}   /   Press Enter for account options.",
        settings.user
    );
    #[cfg(not(nx_login_client))]
    let authenticate = |menu| secret::authenticate(&hash, menu);
    #[cfg(nx_login_client)]
    let authenticate = |menu| secret::login_fixture(&settings.user, &hash, menu);
    let mut failures = 0;
    while failures < 3 {
        match authenticate(true) {
            Ok(secret::Login::Authenticated) => return session_settings(&settings),
            Ok(secret::Login::Menu) => {
                println!("login    Start your saved profile");
                println!("safe     Use a temporary profile, keeping your home files");
                println!("passwd   Change the password and sign in");
                println!("off      Power off");
                let choice = ask("Choice > ")?;
                match choice.as_str() {
                    "off" => return create("/run/login-off", ""),
                    "safe" | "passwd" => {
                        if let Ok(secret::Login::Authenticated) = authenticate(false) {
                            if choice == "safe" {
                                create("/run/safe-profile", "")?;
                                return session_settings(&settings);
                            }
                            change_password()?;
                            return session_settings(&settings);
                        }
                    }
                    _ => continue,
                }
            }
            Err(_) => (),
        }
        failures += 1;
        println!("Login failed.");
        thread::sleep(Duration::from_secs(2));
    }
    Err(Error::other("too many attempts"))
}

fn run() -> io::Result<()> {
    if !cfg!(all(target_os = "linux", target_arch = "x86_64"))
        || (!cfg!(arven_manual) && std::env::args_os().count() != 1)
        || fs::metadata("/proc/self")?.uid() != 0
        || !io::stdin().is_terminal()
        || !io::stdout().is_terminal()
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || !Path::new("/sys/firmware/efi").is_dir()
    {
        return Err(Error::other(
            "requires the Arven Linux 7.4.0 UEFI console",
        ));
    }
    #[cfg(workstation)]
    if fs::read_to_string("/etc/nixith/volume")? != "NX-LUKS2-1\n" {
        return Err(Error::other("expected a LUKS2 workstation"));
    }
    #[cfg(all(nx_login_client, not(nx_pair_test)))]
    const PRODUCT: &str = "NixithLoginTest1";
    #[cfg(all(nx_login_client, nx_pair_test))]
    const PRODUCT: &str = "NixithPairTest01";
    #[cfg(nx_login_client)]
    if fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != PRODUCT
        || fs::read_to_string("/etc/nixith/role")? != "system\n"
    {
        return Err(Error::other("requires the isolated login test guest"));
    }
    let role = fs::read_to_string("/etc/nixith/role")?;
    let cmd = fs::read_to_string("/proc/cmdline")?;
    let flags: Vec<_> = cmd
        .split_whitespace()
        .filter(|s| s.starts_with("nixith."))
        .collect();
    match (role.trim(), flags.as_slice()) {
        #[cfg(not(arven_manual))]
        ("install", ["nixith.install=1"]) => install(),
        #[cfg(arven_manual)]
        ("install", ["nixith.install=1"]) => manual::run(),
        ("system", ["nixith.system=1", _]) if std::env::args_os().count() == 1 => {
            login(boot_id(&cmd)?)?;
            #[cfg(workstation)]
            if !Path::new("/run/login-off").exists() {
                create("/run/nx-save", "")?;
            }
            Ok(())
        }
        _ => Err(Error::other("wrong boot role")),
    }
}

fn main() {
    if let Err(e) = run() {
        eprintln!("Stopped: {e}");
        std::process::exit(1);
    }
}

// Keep the isolated PAM fixture separate from the standard installer modules.
#[cfg(nx_login_module)]
#[path = "../tests/login/module.rs"]
mod login_module;
#[cfg(all(any(nx_login_module, nx_login_client), not(workstation)))]
compile_error!("the login fixture requires a separate Workstation guest");

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn disk_identity() {
        let id = new_id().unwrap();
        let other = new_id().unwrap();
        assert_ne!(id, other);
        assert_ne!(data_id(id), id);
        assert_eq!(uuid(id).len(), 36);
        let arg = format!("nixith.id={}", hex(id));
        assert_eq!(boot_id(&arg).unwrap(), id);
        assert!(boot_id(&format!("{arg} {arg}")).is_err());
        assert!(boot_id(&format!("nixith.id={TEMPLATE}")).is_err());
        assert!(boot_id("nixith.id=bad").is_err());
        let a = plan(512 << 20, id).unwrap();
        let b = plan(512 << 20, other).unwrap();
        assert_ne!(a.front, b.front);
        assert_ne!(a.back, b.back);
    }
    #[test]
    fn personalized_efi_has_fixed_length() {
        let id = new_id().unwrap();
        let mut image = format!("abc nixith.id={TEMPLATE} end").into_bytes();
        let offset = image.len() - 36;
        for bad in [0, offset - 1, offset + 1, usize::MAX] {
            assert!(patch(&mut image, bad, id).is_err());
        }
        patch(&mut image, offset, id).unwrap();
        assert_eq!(image, format!("abc nixith.id={} end", hex(id)).as_bytes());
        assert!(patch(&mut image, offset, id).is_err());
    }
}
