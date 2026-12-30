//! Disk discovery and I/O for the early console. Called before starting any
//! user process. No mount, format or write operation accepts a user pathname.
use super::layout::Layout;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Error};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{FileExt, FileTypeExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::thread;
use std::time::{Duration, Instant};

const O_EXCL: i32 = 0o200;
const O_NOFOLLOW: i32 = 0o400000;
const BLKGETDISKSEQ: usize = 0x80081280;
const BLKGETSIZE64: usize = 0x80081272;
const BLKRRPART: usize = 0x125f;
const BLKFLSBUF: usize = 0x1261;
const CHUNK: usize = 4 << 20;
const BLOCK: &str = "/sys/class/block";
extern "C" {
    fn ioctl(fd: i32, request: usize, ...) -> i32;
}

fn query(file: &File, request: usize) -> io::Result<u64> {
    let mut value: u64 = 0;
    // Both requests write exactly one Linux u64 on x86-64.
    if unsafe { ioctl(file.as_raw_fd(), request, &mut value) } != 0 {
        return Err(Error::last_os_error());
    }
    Ok(value)
}

fn check(condition: bool, message: &str) -> io::Result<()> {
    if !condition {
        return Err(Error::other(message.to_owned()));
    }
    Ok(())
}

fn decimal(text: &str) -> bool {
    !text.is_empty() && text.bytes().all(|c| c.is_ascii_digit())
}

fn whole_name(name: &str) -> bool {
    if let Some(suffix) = name.strip_prefix("sd").or_else(|| name.strip_prefix("vd")) {
        return (1..=4).contains(&suffix.len()) && suffix.bytes().all(|c| c.is_ascii_lowercase());
    }
    if let Some((ctrl, ns)) = name.strip_prefix("nvme").and_then(|s| s.split_once('n')) {
        return decimal(ctrl) && decimal(ns) && !ns.starts_with('0');
    }
    false
}

fn part_name(name: &str, part: u8) -> String {
    if name.starts_with("nvme") {
        format!("{name}p{part}")
    } else {
        format!("{name}{part}")
    }
}

fn usb(path: &Path) -> bool {
    path.iter().any(|c| {
        c.to_str()
            .and_then(|s| s.strip_prefix("usb"))
            .is_some_and(decimal)
    })
}

fn read_text(root: &Path, path: &str) -> io::Result<String> {
    Ok(fs::read_to_string(root.join(path))?.trim().to_owned())
}

fn number(root: &Path, path: &str) -> io::Result<u64> {
    read_text(root, path)?
        .parse()
        .map_err(|_| Error::other("invalid block attribute"))
}

fn label(root: &Path, field: &str) -> String {
    let raw = read_text(root, field).unwrap_or_default();
    let result: String = raw
        .chars()
        .take(40)
        .map(|c| {
            if c.is_ascii_graphic() || c == ' ' {
                c
            } else {
                '?'
            }
        })
        .collect();
    if result.is_empty() {
        "-".to_owned()
    } else {
        result
    }
}

fn dev_t(value: &str) -> io::Result<u64> {
    let parse = |s: &str| {
        s.parse::<u32>()
            .map(u64::from)
            .map_err(|_| Error::other("invalid device number"))
    };
    let (a, b) = value
        .split_once(':')
        .ok_or_else(|| Error::other("missing device number"))?;
    let (major, minor) = (parse(a)?, parse(b)?);
    Ok(
        (minor & 0xff)
            | ((major & 0xfff) << 8)
            | ((minor & !0xff) << 12)
            | ((major & !0xfff) << 32),
    )
}

fn inspect_node(file: &File, root: &Path, seq: u64, size: u64) -> io::Result<()> {
    let meta = file.metadata()?;
    check(
        meta.file_type().is_block_device()
            && meta.rdev() == dev_t(&read_text(root, "dev")?)?
            && query(file, BLKGETDISKSEQ)? == seq
            && query(file, BLKGETSIZE64)? == size,
        "disk identity or size changed",
    )
}

fn open_node(name: &str, write: bool) -> io::Result<File> {
    OpenOptions::new()
        .read(true)
        .write(write)
        .custom_flags(O_NOFOLLOW | if write { O_EXCL } else { 0 })
        .open(Path::new("/dev").join(name))
}

fn unused(dir: &Path) -> io::Result<()> {
    check(
        fs::read_dir(dir.join("holders"))?.next().is_none() && number(dir, "ro")? == 0,
        "device is busy or read-only",
    )
}

fn flush(file: &File) -> io::Result<()> {
    file.sync_all()?;
    // Invalidate this exclusively held block device's cache before read-back.
    if unsafe { ioctl(file.as_raw_fd(), BLKFLSBUF, 0usize) } != 0 {
        return Err(Error::last_os_error());
    }
    Ok(())
}

fn verify_at(file: &File, offset: u64, expected: &[u8]) -> io::Result<()> {
    let mut chunk = vec![0; expected.len().min(CHUNK)];
    for (i, data) in expected.chunks(CHUNK).enumerate() {
        let read = &mut chunk[..data.len()];
        file.read_exact_at(read, offset + (i * CHUNK) as u64)?;
        check(read == data, "disk read-back mismatch")?;
    }
    Ok(())
}

#[cfg(test)]
fn scan(file: &File, size: u64) -> io::Result<()> {
    scan_progress(file, size, |_| Ok(()))
}

fn scan_progress(
    file: &File,
    size: u64,
    mut progress: impl FnMut(u64) -> io::Result<()>,
) -> io::Result<()> {
    let mut bytes = vec![0; CHUNK];
    let mut pos = 0u64;
    let mut last = Instant::now();
    while pos < size {
        let n = (size - pos).min(CHUNK as u64) as usize;
        file.read_exact_at(&mut bytes[..n], pos)?;
        check(
            bytes[..n].iter().all(|&b| b == 0),
            "Non-empty disk. No changes made.",
        )?;
        pos += n as u64;
        if last.elapsed() >= Duration::from_millis(100) || pos == size {
            progress(pos)?;
            last = Instant::now();
        }
    }
    Ok(())
}

#[derive(Eq, PartialEq, Debug)]
pub struct Disk {
    pub name: String,
    pub size: u64,
    pub model: String,
    pub serial: String,
    sys: PathBuf,
    dev: u64,
    seq: u64,
}

impl Disk {
    fn inspect(name: &str, fresh: bool) -> io::Result<Self> {
        check(whole_name(name), "unsupported drive name")?;
        let sys = Path::new(BLOCK).join(name).canonicalize()?;
        check(
            sys.starts_with("/sys/devices")
                && !usb(&sys)
                && !sys.join("partition").try_exists()?
                && number(&sys, "removable")? == 0
                && number(&sys, "queue/logical_block_size")? == 512
                && fs::read_dir(sys.join("slaves"))?.next().is_none(),
            "unsupported drive",
        )?;
        unused(&sys)?;
        if fresh {
            for entry in fs::read_dir(&sys)? {
                let item = entry?;
                if item.file_type()?.is_dir() {
                    check(
                        !item.path().join("partition").try_exists()?,
                        "disk already partitioned",
                    )?;
                }
            }
        }
        let size = number(&sys, "size")?
            .checked_mul(512)
            .ok_or_else(|| Error::other("invalid disk length"))?;
        check(
            (512 << 20..=16u64 << 40).contains(&size),
            "expected 512 MiB to 16 TiB",
        )?;
        let seq = number(&sys, "diskseq")?;
        let dev = dev_t(&read_text(&sys, "dev")?)?;
        Ok(Self {
            name: name.to_owned(),
            size,
            dev,
            seq,
            model: label(&sys, "device/model"),
            serial: if name.starts_with("vd") {
                label(&sys, "serial")
            } else {
                label(&sys, "device/serial")
            },
            sys,
        })
    }

    pub fn list(fresh: bool) -> io::Result<Vec<Self>> {
        let mut disks = Vec::new();
        for entry in fs::read_dir(BLOCK)? {
            if let Some(name) = entry?.file_name().to_str() {
                if let Ok(disk) = Self::inspect(name, fresh) {
                    disks.push(disk);
                }
            }
        }
        disks.sort_by(|a, b| a.name.cmp(&b.name));
        Ok(disks)
    }

    fn same(&self, fresh: bool) -> io::Result<()> {
        check(
            Self::inspect(&self.name, fresh)? == *self,
            "drive changed, unplugged or busy",
        )
    }

    fn open(&self, write: bool) -> io::Result<File> {
        self.same(write)?;
        let file = open_node(&self.name, write)?;
        inspect_node(&file, &self.sys, self.seq, self.size)?;
        Ok(file)
    }

    pub fn blank(&self, progress: impl FnMut(u64) -> io::Result<()>) -> io::Result<File> {
        let file = self.open(true)?;
        scan_progress(&file, self.size, progress)?;
        self.same(true)?;
        Ok(file)
    }

    pub fn matches(&self, gpt: &Layout) -> io::Result<()> {
        let file = self.open(false)?;
        verify_at(&file, 0, &gpt.front)?;
        verify_at(&file, self.size - gpt.back.len() as u64, &gpt.back)
    }

    pub fn partition(&self, file: File, gpt: &Layout) -> io::Result<()> {
        self.same(true)?;
        inspect_node(&file, &self.sys, self.seq, self.size)?;
        let end = self.size - gpt.back.len() as u64;
        file.write_all_at(&gpt.back, end)?;
        flush(&file)?;
        verify_at(&file, end, &gpt.back)?;
        file.write_all_at(&gpt.front, 0)?;
        flush(&file)?;
        verify_at(&file, 0, &gpt.front)?;
        if unsafe { ioctl(file.as_raw_fd(), BLKRRPART, 0usize) } != 0 {
            return Err(Error::last_os_error());
        }
        drop(file);
        for _ in 0..100 {
            if Path::new("/dev")
                .join(part_name(&self.name, 2))
                .try_exists()?
            {
                return self.matches(gpt);
            }
            thread::sleep(Duration::from_millis(50));
        }
        Err(Error::other("partition devices did not appear"))
    }

    fn part(&self, gpt: &Layout, part: u8, write: bool) -> io::Result<(PathBuf, File)> {
        self.matches(gpt)?;
        let (offset, size) = match part {
            1 => (gpt.esp_offset, gpt.esp_size),
            2 => (gpt.data_offset, gpt.data_size),
            _ => return Err(Error::other("unexpected partition number")),
        };
        let name = part_name(&self.name, part);
        let sys = Path::new(BLOCK).join(&name).canonicalize()?;
        check(
            sys == self.sys.join(&name)
                && number(&sys, "partition")? == u64::from(part)
                && number(&sys, "start")? == offset / 512
                && number(&sys, "size")? == size / 512,
            "unexpected partition geometry",
        )?;
        unused(&sys)?;
        let fd = open_node(&name, write)?;
        inspect_node(&fd, &sys, self.seq, size)?;
        self.same(false)?;
        Ok((Path::new("/dev").join(name), fd))
    }

    pub fn data(&self, gpt: &Layout) -> io::Result<(PathBuf, File)> {
        self.part(gpt, 2, false)
    }

    #[cfg(workstation)]
    pub fn mapped(&self, gpt: &Layout, expected: &str) -> io::Result<(PathBuf, File)> {
        self.matches(gpt)?;
        let part = part_name(&self.name, 2);
        let source = self.sys.join(&part);
        let expected_uuid = format!("CRYPT-LUKS2-{}-nx-state", expected.replace('-', ""));
        for item in fs::read_dir(BLOCK)? {
            let item = item?;
            let name = item.file_name();
            let Some(name) = name.to_str() else { continue };
            if !name.strip_prefix("dm-").is_some_and(decimal) {
                continue;
            }
            let sys = item.path().canonicalize()?;
            if read_text(&sys, "dm/name")? != "nx-state" {
                continue;
            }
            check(
                read_text(&sys, "dm/uuid")? == expected_uuid
                    && sys.join("slaves").join(&part).canonicalize()? == source
                    && fs::read_dir(sys.join("slaves"))?.count() == 1
                    && source.join("holders").join(name).canonicalize()? == sys
                    && number(&source, "partition")? == 2
                    && number(&source, "start")? == gpt.data_offset / 512
                    && number(&source, "size")? == gpt.data_size / 512,
                "unexpected encrypted data mapping",
            )?;
            unused(&sys)?;
            let sectors = number(&sys, "size")?;
            check(
                sectors > 0 && sectors < gpt.data_size / 512,
                "invalid encrypted data size",
            )?;
            let file = open_node(name, false)?;
            inspect_node(&file, &sys, number(&sys, "diskseq")?, sectors * 512)?;
            self.same(false)?;
            return Ok((Path::new("/dev").join(name), file));
        }
        Err(Error::other("no verified nx-state mapping"))
    }

    pub fn install_esp(&self, gpt: &Layout, esp: &[u8]) -> io::Result<()> {
        check(
            esp.len() as u64 == gpt.esp_size,
            "wrong boot partition size",
        )?;
        let (_, file) = self.part(gpt, 1, true)?;
        // Publish the boot sector last, after verifying the FAT and EFI file.
        file.write_all_at(&esp[512..], 512)?;
        flush(&file)?;
        verify_at(&file, 512, &esp[512..])?;
        file.write_all_at(&esp[..512], 0)?;
        flush(&file)?;
        verify_at(&file, 0, &esp[..512])
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::fd::FromRawFd;
    extern "C" {
        fn memfd_create(name: *const u8, flags: i32) -> i32;
    }
    #[test]
    fn permitted_devices() {
        for name in ["sda", "sdaz", "vdb", "nvme1n1", "nvme0n23"] {
            assert!(whole_name(name));
        }
        for name in [
            "",
            "sda1",
            "sdb/",
            "sda\n",
            "vda2",
            "nvme2n01",
            "nvme0n1p2",
            "nvmen1",
            "nvmenn",
            "loop0",
            "md1",
            "dm-0",
            "mmcblk0",
            "../sda",
        ] {
            assert!(!whole_name(name));
        }
        assert_eq!(part_name("nvme2n1", 2), "nvme2n1p2");
        assert_eq!(part_name("sdaa", 1), "sdaa1");
        assert!(usb(Path::new("/sys/devices/pci/usb3/3-2/block/sda")));
        assert!(!usb(Path::new("/sys/devices/pci/ata1/host0/block/sda")));
    }
    #[test]
    fn major_minor_and_overflow() {
        assert_eq!(dev_t("8:16").unwrap(), 0x810);
        assert_eq!(dev_t("259:301").unwrap(), 0x11032d);
        assert!(dev_t("4294967296:0").is_err());
    }
    #[test]
    fn full_scan_and_short_reads() {
        let raw = unsafe { memfd_create(b"test\0".as_ptr(), 1) };
        assert!(raw >= 0);
        let file = unsafe { File::from_raw_fd(raw) };
        let bytes = CHUNK as u64 * 2 + 19;
        file.set_len(bytes).unwrap();
        scan(&file, bytes).unwrap();
        assert!(scan(&file, bytes + 1).is_err());
        for pos in [0, CHUNK as u64 - 1, CHUNK as u64, bytes / 2, bytes - 1] {
            file.write_all_at(&[1], pos).unwrap();
            assert!(scan(&file, bytes).is_err());
            verify_at(&file, pos, &[1]).unwrap();
            assert!(verify_at(&file, pos, &[0]).is_err());
            file.write_all_at(&[0], pos).unwrap();
        }
    }
}
