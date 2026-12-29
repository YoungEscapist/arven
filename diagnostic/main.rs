//! RAM-only UEFI hardware check. Read kernel inventory as an unprivileged user.
//! No command execution, driver binding, network connections or disk access.
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

const WIDTH: usize = 76;
const HEIGHT: usize = 22;
const LINES: usize = 13;
const NORMAL: &str = "0;37;40";
const FAINT: &str = "0;36;40";
const ACCENT: &str = "1;36;40";
const TITLE: &str = "1;37;44";
const GOOD: &str = "1;32;40";
const WARN: &str = "1;33;40";

fn clean(text: &str) -> String {
    text.split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .map(|c| {
            if c.is_ascii_graphic() || c == ' ' {
                c
            } else {
                '?'
            }
        })
        .take(128)
        .collect()
}

fn read(path: impl AsRef<Path>) -> String {
    let mut buffer = String::new();
    if let Ok(file) = File::open(path) {
        let _ = file.take(32768).read_to_string(&mut buffer);
    }
    buffer
}

fn value(path: impl AsRef<Path>) -> String {
    let result = clean(&read(path));
    if result.is_empty() {
        "unavailable".into()
    } else {
        result
    }
}

fn first(text: &str, key: &str) -> String {
    text.lines()
        .filter_map(|line| line.split_once(':'))
        .find_map(|(k, v)| (k.trim() == key).then(|| clean(v)))
        .unwrap_or_else(|| "unavailable".into())
}

fn entries(path: &str) -> Vec<PathBuf> {
    let mut list: Vec<_> = fs::read_dir(path)
        .into_iter()
        .flatten()
        .filter_map(Result::ok)
        .take(4096)
        .map(|p| p.path())
        .collect();
    list.sort();
    list
}

fn hardware(class: &str) -> Option<&'static str> {
    Some(match class.get(..6)? {
        "0x0300" | "0x0302" | "0x0380" => "Graphics",
        "0x0200" => "Ethernet",
        "0x0280" => "Wireless/net",
        "0x0401" | "0x0403" => "Audio",
        "0x0c03" => "USB",
        "0x0108" => "NVMe",
        "0x0106" => "SATA",
        "0x0104" => "RAID",
        _ => return None,
    })
}

fn pci() -> Vec<(String, String)> {
    let mut rows = Vec::new();
    for dir in entries("/sys/bus/pci/devices") {
        let Some(kind) = hardware(&value(dir.join("class"))) else {
            continue;
        };
        let vendor = value(dir.join("vendor"));
        let maker = match vendor.as_str() {
            "0x10de" => "NVIDIA",
            "0x1022" | "0x1002" => "AMD",
            "0x8086" => "Intel",
            "0x14c3" => "MediaTek",
            "0x10ec" => "Realtek",
            "0x1af4" => "Virtio",
            "0x1234" | "0x1b36" => "QEMU",
            _ => "",
        };
        let device = value(dir.join("device"));
        let id = format!(
            "{}:{}",
            vendor.trim_start_matches("0x"),
            device.trim_start_matches("0x")
        );
        let slot = clean(&dir.file_name().unwrap().to_string_lossy());
        let driver = fs::read_link(dir.join("driver"))
            .ok()
            .and_then(|path| path.file_name().map(|name| clean(&name.to_string_lossy())))
            .unwrap_or_else(|| "-".into());
        rows.push((
            kind.to_string(),
            format!("{slot}  {id}  {maker:9}  {driver}"),
        ));
    }
    rows.sort();
    rows
}

fn key_devices() -> Vec<(String, String)> {
    let text = read("/proc/bus/input/devices");
    let mut devices = Vec::new();
    for block in text.split("\n\n") {
        if !block
            .lines()
            .any(|l| l.starts_with("H:") && l.split_whitespace().any(|x| x == "kbd"))
        {
            continue;
        }
        let name = block
            .lines()
            .find_map(|l| l.strip_prefix("N: Name="))
            .unwrap_or("keyboard");
        let bus = if block.contains("Bus=0003") {
            "USB keyboard"
        } else {
            "Keyboard"
        };
        devices.push((bus.into(), clean(name.trim_matches('"'))));
    }
    devices
}

fn summary() -> Vec<(String, String)> {
    let info = read("/proc/cpuinfo");
    let cpus = info.lines().filter(|s| s.starts_with("processor")).count();
    let mem = first(&read("/proc/meminfo"), "MemTotal");
    let mib = mem
        .split_whitespace()
        .next()
        .and_then(|s| s.parse::<u64>().ok())
        .unwrap_or_default()
        / 1024;
    let mut platform = value("/sys/class/dmi/id/board_name");
    if platform == "unavailable" {
        platform = value("/sys/class/dmi/id/product_name");
    }
    let fw = if Path::new("/sys/firmware/efi").is_dir() {
        "UEFI"
    } else {
        "unknown"
    };
    let fb = value("/sys/class/graphics/fb0/name");
    let mode = value("/sys/class/graphics/fb0/virtual_size").replace(',', " x ");
    let uid = fs::metadata("/proc/self")
        .map(|m| m.uid())
        .unwrap_or_default();
    let disks = entries("/sys/class/block").len();
    let net = entries("/sys/class/net").len().saturating_sub(1);
    let graphics = pci()
        .into_iter()
        .find(|row| row.0 == "Graphics")
        .map(|row| row.1)
        .unwrap_or_else(|| "no PCI display".into());
    vec![
        (
            "System".into(),
            format!(
                "Linux {}  /  x86-64  /  {fw}",
                value("/proc/sys/kernel/osrelease")
            ),
        ),
        ("Board".into(), platform),
        ("Processor".into(), first(&info, "model name")),
        (
            "Memory".into(),
            format!("{mib} MiB   /   {cpus} logical CPUs"),
        ),
        ("Display".into(), format!("{mode}   {fb}")),
        ("Graphics".into(), graphics),
        (
            "Input".into(),
            format!("{} keyboard interfaces   /   tty1", key_devices().len()),
        ),
        (
            "Session".into(),
            format!("{} as PID 1   /   screen UID {uid}", value("/proc/1/comm")),
        ),
        (
            "Storage".into(),
            format!("{disks} block devices   /   no disk mounts"),
        ),
        (
            "Network".into(),
            format!("{net} external interfaces   /   offline"),
        ),
    ]
}

fn input() -> Vec<(String, String)> {
    let modules = read("/proc/modules");
    let mut rows = Vec::new();
    for name in [
        "xhci_pci",
        "usbhid",
        "hid_generic",
        "i8042",
        "atkbd",
        "evdev",
    ] {
        let ready = modules
            .lines()
            .any(|l| l.split_whitespace().next() == Some(name));
        rows.push((name.into(), if ready { "loaded" } else { "absent" }.into()));
    }
    rows.extend(key_devices());
    rows
}

fn services() -> Vec<(String, String)> {
    let mut list = Vec::new();
    for dir in entries("/proc") {
        let Ok(pid) = dir.file_name().unwrap().to_string_lossy().parse::<u32>() else {
            continue;
        };
        let status = read(dir.join("status"));
        let ppid = first(&status, "PPid");
        let name = first(&status, "Name");
        let uid = first(&status, "Uid");
        if ppid == "2" || pid == 2 || uid.is_empty() {
            continue;
        }
        let uid = uid.split_whitespace().next().unwrap_or("-");
        list.push((
            pid,
            format!("PID {pid}"),
            format!("{name:17} parent {ppid:6} UID {uid}"),
        ));
    }
    list.sort();
    list.into_iter()
        .map(|(_, label, message)| (label, message))
        .collect()
}

struct Screen {
    tty: File,
    x: usize,
    y: usize,
}

impl Screen {
    fn new(tty: File) -> Self {
        // Linux TIOCGWINSZ returns four u16 values (rows, cols, xpixel, ypixel).
        extern "C" {
            fn ioctl(fd: i32, request: u64, size: *mut u16) -> i32;
        }
        let mut size = [0u16; 4];
        if unsafe { ioctl(tty.as_raw_fd(), 0x5413, size.as_mut_ptr()) } != 0 {
            size = [25, 80, 0, 0];
        }
        let x = usize::from(size[1]).saturating_sub(WIDTH) / 2 + 1;
        let y = usize::from(size[0]).saturating_sub(HEIGHT) / 2 + 1;
        Self { tty, x, y }
    }

    fn draw(&mut self, page: usize, note: &str) -> io::Result<()> {
        let mut data = String::from("\x1b[0m\x1b[?25l\x1b[2J");
        {
            use std::fmt::Write as _;
            let mut line = |row: usize, style: &str, text: &str| {
                let shown: String = text.chars().take(WIDTH).collect();
                write!(
                    data,
                    "\x1b[{};{}H\x1b[{style}m{shown:<WIDTH$}",
                    self.y + row,
                    self.x
                )
                .unwrap();
            };
            line(
                0,
                TITLE,
                "  NixithOS Next                                      HARDWARE CHECK   7.4   ",
            );
            line(
                2,
                ACCENT,
                "  1  Overview       2  PCI controllers       3  Keyboard       4  Processes",
            );
            let (title, items) = match page {
                2 => (
                    "PCI   /   Address, vendor:device, vendor, bound driver",
                    pci(),
                ),
                3 => ("KEYBOARD   /   Input modules and interfaces", input()),
                4 => (
                    "PROCESSES   /   Userspace processes in this session",
                    services(),
                ),
                _ => ("OVERVIEW   /   This session runs in RAM", summary()),
            };
            line(4, GOOD, &format!("  {title}"));
            for (i, (key, val)) in items.iter().take(LINES).enumerate() {
                line(5 + i, NORMAL, &format!("  {key:16}{val}"));
            }
            if items.is_empty() {
                line(6, WARN, "  No matching devices found.");
            }
            if items.len() > LINES {
                line(18, WARN, &format!("  {} more entries", items.len() - LINES));
            }
            line(
                19,
                FAINT,
                "  No installation or network. Automatic poweroff after 10 minutes.",
            );
            if !note.is_empty() {
                line(18, WARN, note)
            }
            line(
                21,
                NORMAL,
                "  Choose 1-4 or type off, then press Enter   > ",
            );
            write!(
                data,
                "\x1b[{};{}H\x1b[0m\x1b[?25h",
                self.y + 21,
                self.x + 47
            )
            .unwrap();
        }
        self.tty.write_all(data.as_bytes())?;
        self.tty.flush()
    }

    fn run(&mut self) -> io::Result<()> {
        let mut keys = BufReader::new(self.tty.try_clone()?);
        let mut page = 1;
        let mut note = "";
        loop {
            self.draw(page, note)?;
            let mut line = Vec::new();
            if keys.by_ref().take(4096).read_until(b'\n', &mut line)? == 0 {
                break;
            }
            note = "";
            match line.strip_suffix(b"\n").unwrap_or(&line) {
                b"1" => page = 1,
                b"2" => page = 2,
                b"3" => page = 3,
                b"4" => page = 4,
                b"" => (),
                b"off" => break,
                _ => note = "  Use a page number, Enter to refresh, or off to power down.",
            }
        }
        self.tty
            .write_all(b"\x1b[0m\x1b[2J\x1b[HPowering down NixithOS Next...\r\n")?;
        Ok(())
    }
}

fn main() -> io::Result<()> {
    if fs::metadata("/proc/self")?.uid() != 1000
        || value("/proc/1/comm") != "ninit"
        || value("/proc/sys/kernel/osrelease") != "7.4.0"
    {
        return Err(io::Error::other(
            "requires the Linux 7.4 diagnostic session",
        ));
    }
    let tty = OpenOptions::new()
        .read(true)
        .write(true)
        .open("/dev/tty1")?;
    // XHCI registers before the USB keyboard finishes enumeration.
    for _ in 0..30 {
        if !key_devices().is_empty() {
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    Screen::new(tty).run()?;
    OpenOptions::new()
        .write(true)
        .open("/run/logout")?
        .write_all(b"x")?;
    std::thread::sleep(std::time::Duration::from_secs(30));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn firmware_strings_are_printable_and_bounded() {
        assert_eq!(clean("   A\tB\x1b[2J\n©"), "A B?[2J ?");
        assert_eq!(clean(&"N".repeat(256)).len(), 128);
        assert_eq!(first("Uid:\t1000\t1000\nPPid:\t7\n", "PPid"), "7");
    }
    #[test]
    fn controllers_are_classified_by_pci_class() {
        assert_eq!(hardware("0x030000"), Some("Graphics"));
        assert_eq!(hardware("0x028000"), Some("Wireless/net"));
        assert_eq!(hardware("0x0c0330"), Some("USB"));
        assert_eq!(hardware("0x010802"), Some("NVMe"));
        assert_eq!(hardware("0x060400"), None);
    }
}
