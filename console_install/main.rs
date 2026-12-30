//! The console has two fixed roles. All device names originate in sysfs.
//! Never launch this program as a host installation utility.
mod device;
mod layout;
#[cfg(workstation)]
mod luks;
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
    let mut sb = [0; 120];
    file.read_exact_at(&mut sb, 1024)?;
    if sb[56..58] != [0x53, 0xef] || sb[104..120] != data_id(id) {
        return Err(Error::other("unexpected data filesystem"));
    }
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
    let meta = fs::symlink_metadata(path)?;
    if !meta.is_file()
        || meta.uid() != 0
        || meta.mode() & 0o777 != 0o600
        || meta.nlink() != 1
        || meta.len() > 256
    {
        return Err(Error::other("invalid local account file"));
    }
    fs::read_to_string(path)
}

fn provision(disk: &Disk, gpt: &Layout, id: Id, hash: &str) -> io::Result<()> {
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
    drop(guard);
    mount(disk, gpt, id)?;
    fs::set_permissions(STATE, Permissions::from_mode(0o700))?;
    create("/state/identity", &hex(id))?;
    create("/state/password", hash)?;
    if private("/state/identity")? != hex(id) || private("/state/password")? != hash {
        return Err(Error::other("local account verification failed"));
    }
    File::open(STATE)?.sync_all()?;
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

fn choose() -> io::Result<Option<Disk>> {
    loop {
        let disks = Disk::list(true)?;
        println!("\nCandidates  |  512-byte sectors, 512 MiB to 16 TiB, no partitions");
        if disks.is_empty() {
            println!("No eligible disk. Check the drive or rescan.");
        }
        for d in &disks {
            println!(
                "  {:<12} {:>10} MiB   {}   SN {}",
                d.name,
                d.size >> 20,
                d.model,
                d.serial
            );
        }
        let name = ask("Disk name, rescan or off > ")?;
        if name == "off" {
            return Ok(None);
        }
        if name == "rescan" {
            continue;
        }
        if let Some(disk) = disks.into_iter().find(|d| d.name == name) {
            return Ok(Some(disk));
        }
        println!("Select a disk by the exact name shown above.");
    }
}

fn install() -> io::Result<()> {
    println!("\x1b[2J\x1b[H\x1b[1;36mNixithOS Next   /   Console installer   /   Linux 7.4.0   /   UEFI\x1b[0m");
    println!("Use a dedicated zero-filled disk. Existing files cannot be migrated.");
    println!("The installer checks every byte before asking to write. Large disks take time.");
    #[cfg(not(workstation))]
    println!("Offline system, one local account (demo), unencrypted ext4 storage.");
    #[cfg(workstation)]
    println!("Workstation   LUKS2 data   /   unencrypted UEFI boot   /   one local account (demo)");
    println!("Keyboard   US layout   /   Password input is hidden   /   No network");
    while let Some(disk) = choose()? {
        println!(
            "Checking all {} MiB on {}. No writes yet.",
            disk.size >> 20,
            disk.name
        );
        let file = match disk.blank() {
            Ok(f) => f,
            Err(e) => {
                println!("Refused: {e}");
                continue;
            }
        };
        println!("Empty disk confirmed. Set a local login password (10 to 128 bytes).");
        let hash = match secret::setup() {
            Ok(s) => s,
            Err(e) => {
                println!("{e} No changes made.");
                continue;
            }
        };
        #[cfg(workstation)]
        let pass = {
            println!("Choose a different disk passphrase (16 to 128 printable US characters).");
            println!("Keep it safe. There is no recovery key. Unlock the disk before signing in.");
            match secret::enroll_disk(&hash) {
                Ok(pass) => pass,
                Err(e) => {
                    println!("{e} No changes made.");
                    continue;
                }
            }
        };
        let id = new_id()?;
        let gpt = plan(disk.size, id)?;
        let mut esp = fs::read("/etc/nixith/esp.img")?;
        if esp.len() as u64 != gpt.esp_size {
            return Err(Error::other("invalid embedded EFI partition"));
        }
        let offset = fs::read_to_string("/etc/nixith/esp.offset")?
            .trim()
            .parse()
            .map_err(Error::other)?;
        patch(&mut esp, offset, id)?;
        println!(
            "\nTarget   /dev/{}   {} MiB   {}   SN {}",
            disk.name,
            disk.size >> 20,
            disk.model,
            disk.serial
        );
        #[cfg(workstation)]
        println!(
            "Layout   GPT   128 MiB FAT32 boot (open)   {} MiB LUKS2 (ext4 inside)",
            gpt.data_size >> 20
        );
        #[cfg(not(workstation))]
        println!(
            "Layout   GPT   128 MiB FAT32 boot   {} MiB ext4 data",
            gpt.data_size >> 20
        );
        let confirm = format!("install {}", disk.name);
        if ask(&format!("Type '{confirm}' to write or Enter to cancel > "))? != confirm {
            println!("Cancelled. No changes made.");
            continue;
        }
        println!("Do not power off or unplug the disk until the installation finishes.");
        println!("[1/3] Writing and checking both GPT copies...");
        disk.partition(file, &gpt)?;
        #[cfg(workstation)]
        {
            println!("[2/3] Initializing LUKS2, checking unlock and creating ext4...");
            luks::format(&disk, &gpt, id, pass)?;
        }
        #[cfg(not(workstation))]
        println!("[2/3] Formatting data and saving the login...");
        provision(&disk, &gpt, id, &hash)?;
        #[cfg(workstation)]
        luks::close()?;
        println!("[3/3] Installing and checking the UEFI system...");
        disk.install_esp(&gpt, &esp)?;
        disk.matches(&gpt)?;
        #[cfg(workstation)]
        create("/run/nx-save", "")?;
        println!("\x1b[1;32mInstallation complete.\x1b[0m Remove the installer after poweroff.");
        println!("Select this disk in your firmware boot menu. Log in as demo.");
        thread::sleep(Duration::from_secs(3));
        return Ok(());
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
            return Err(Error::other("no matching NixithOS disk or damaged GPT"));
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
    println!(
        "\x1b[2J\x1b[H\x1b[1;36mNixithOS Next   /   Linux 7.4.0   /   ninit   /   {} \x1b[0m",
        disk.name
    );
    println!("Local login   demo   /   Press Enter for account options.");
    let mut failures = 0;
    while failures < 3 {
        match secret::authenticate(&hash, true) {
            Ok(secret::Login::Authenticated) => return Ok(()),
            Ok(secret::Login::Menu) => {
                println!("login    Start your saved profile");
                println!("safe     Use a temporary profile, keeping your home files");
                println!("passwd   Change the password and sign in");
                println!("off      Power off");
                let choice = ask("Choice > ")?;
                match choice.as_str() {
                    "off" => return create("/run/login-off", ""),
                    "safe" | "passwd" => {
                        if let Ok(secret::Login::Authenticated) = secret::authenticate(&hash, false)
                        {
                            if choice == "safe" {
                                return create("/run/safe-profile", "");
                            }
                            return change_password();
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
        || std::env::args_os().count() != 1
        || fs::metadata("/proc/self")?.uid() != 0
        || !io::stdin().is_terminal()
        || !io::stdout().is_terminal()
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || !Path::new("/sys/firmware/efi").is_dir()
    {
        return Err(Error::other(
            "requires the NixithOS Linux 7.4.0 UEFI console",
        ));
    }
    #[cfg(workstation)]
    if fs::read_to_string("/etc/nixith/volume")? != "NX-LUKS2-1\n" {
        return Err(Error::other("expected a LUKS2 workstation"));
    }
    let role = fs::read_to_string("/etc/nixith/role")?;
    let cmd = fs::read_to_string("/proc/cmdline")?;
    let flags: Vec<_> = cmd
        .split_whitespace()
        .filter(|s| s.starts_with("nixith."))
        .collect();
    match (role.trim(), flags.as_slice()) {
        ("install", ["nixith.install=1"]) => install(),
        ("system", ["nixith.system=1", _]) => {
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
