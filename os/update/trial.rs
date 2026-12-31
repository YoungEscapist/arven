//! Only compiled for tests/persistent.py. All device names and mount points
//! are fixed. No host paths, device arguments or boot scripts from the release.
use super::{invalid, Images};
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::unix::fs::FileTypeExt;
use std::path::Path;
use std::process::Command;

const SERIAL: &str = env!("NIXITH_TRIAL_SERIAL");
const DISK_SHA: &str = env!("NIXITH_TRIAL_SHA");
const INITIAL: &[u8] = include_bytes!(env!("NIXITH_INITIAL_ENV"));
const ARMED: &[u8] = include_bytes!(env!("NIXITH_ARMED_ENV"));
const MOUNT: &str = "/run/trial-disk";
const DEVICE: &str = "/dev/vda1";
const DISK: &str = "/dev/vda";

fn require(ok: bool, why: &str) -> io::Result<()> {
    if ok {
        Ok(())
    } else {
        Err(invalid(why))
    }
}

fn value(path: &str) -> io::Result<String> {
    Ok(fs::read_to_string(path)?.trim().to_owned())
}

fn busybox(args: &[&str]) -> io::Result<()> {
    let code = Command::new("/bin/busybox")
        .env_clear()
        .args(args)
        .status()?;
    require(code.success(), &format!("guest {} failed", args[0]))
}

fn guarded_device(cmdline: &str) -> io::Result<()> {
    let flag = format!("nixith.trial-test={SERIAL}");
    require(
        cmdline.split_whitespace().any(|arg| arg == flag)
            && value("/proc/sys/kernel/osrelease")? == "7.4.0"
            && value("/sys/class/dmi/id/sys_vendor")? == "NixithTest"
            && value("/sys/class/dmi/id/product_serial")? == SERIAL,
        "trial guest identity mismatch",
    )?;
    for name in [
        "virtio_ring",
        "virtio",
        "virtio_pci_modern_dev",
        "virtio_pci_legacy_dev",
        "virtio_pci",
        "virtio_blk",
        "mbcache",
        "ext2",
    ] {
        if !Path::new("/sys/module").join(name).try_exists()? {
            busybox(&["insmod", &format!("/trial/{name}.ko")])?;
        }
    }
    require(
        fs::symlink_metadata(DISK)?.file_type().is_block_device()
            && !Path::new("/sys/class/block/vdb").try_exists()?
            && value("/sys/class/block/vda/serial")? == SERIAL
            && value("/sys/class/block/vda/ro")? == "0",
        "unexpected trial device",
    )?;
    // Geometry is pinned to tools/disk.py. Do not mount even read-only until
    // both the geometry and all bytes of the freshly prepared image match.
    require(
        value("/sys/class/block/vda/size")? == "524288"
            && fs::symlink_metadata(DEVICE)?.file_type().is_block_device()
            && value("/sys/class/block/vda1/start")? == "2048"
            && value("/sys/class/block/vda1/size")? == "522240",
        "unexpected trial geometry",
    )?;
    let actual = Command::new("/bin/busybox")
        .env_clear()
        .args(["sha256sum", DISK])
        .output()?;
    require(
        actual.status.success() && actual.stdout == format!("{DISK_SHA}  {DISK}\n").as_bytes(),
        "trial disk content mismatch",
    )
}

fn same(path: &Path, expected: &[u8]) -> io::Result<()> {
    let meta = fs::symlink_metadata(path)?;
    require(
        meta.is_file() && meta.len() == expected.len() as u64 && fs::read(path)? == expected,
        &format!("trial data mismatch at {}", path.display()),
    )
}

fn write_new(path: &Path, expected: &[u8]) -> io::Result<()> {
    let mut file = File::create_new(path)?;
    file.write_all(expected)?;
    file.sync_all()?;
    drop(file);
    same(path, expected)
}

fn check_base(root: &Path, images: &Images) -> io::Result<()> {
    same(&root.join("A/generation.json"), &images.metadata[0])?;
    same(&root.join("A/nit.lock"), &images.metadata[1])?;
    same(&root.join("A/bzImage"), &images.kernel)
}

fn files(images: &Images) -> [(&'static str, &[u8]); 4] {
    [
        ("bzImage", &images.kernel),
        ("initrd", &images.initrd),
        ("generation.json", &images.metadata[2]),
        ("nit.lock", &images.metadata[3]),
    ]
}

fn cut(cmdline: &str, point: &str) -> io::Result<()> {
    let flag = format!("nixith.trial-cut={point}");
    if cmdline.split_whitespace().any(|arg| arg == flag) {
        // Only the disposable test QEMU will be stopped by the harness. A
        // missing harness must not let a fault-injected update arm itself.
        println!("NIXITH-TRIAL-PAUSED {point}");
        io::stdout().flush()?;
        std::thread::sleep(std::time::Duration::from_secs(30));
        return Err(invalid("trial fault injection timed out"));
    }
    Ok(())
}

fn stage(root: &Path, images: &Images, cmdline: &str) -> io::Result<()> {
    let slot = root.join("B");
    let pending = root.join(".incoming-B");
    let grub = root.join("grub");
    let active = grub.join("grubenv");
    let next = grub.join(".trialenv");
    check_base(root, images)?;
    same(&active, INITIAL)?;
    require(!slot.try_exists()?, "trial slot already exists")?;
    fs::create_dir(&pending)?;
    for (name, data) in files(images) {
        write_new(&pending.join(name), data)?;
    }
    File::open(&pending)?.sync_all()?;
    File::open(root)?.sync_all()?;
    cut(cmdline, "staged")?;
    // The pinned, freshly mounted test disk has one writer. Publish the entire
    // directory before changing GRUB's one-boot selection.
    fs::rename(&pending, &slot)?;
    File::open(root)?.sync_all()?;
    cut(cmdline, "published")?;
    write_new(&next, ARMED)?;
    same(&active, INITIAL)?;
    fs::rename(&next, &active)?;
    File::open(grub)?.sync_all()?;
    Ok(())
}

fn mounted(options: &str, op: impl FnOnce(&Path) -> io::Result<()>) -> io::Result<()> {
    busybox(&["mount", "-t", "ext2", "-o", options, DEVICE, MOUNT])?;
    let result = op(Path::new(MOUNT));
    busybox(&["umount", MOUNT])?;
    result
}

pub(super) fn publish(images: &Images) -> io::Result<()> {
    let cmdline = value("/proc/cmdline")?;
    guarded_device(&cmdline)?;
    // Exclusive directory also excludes concurrent attempts in this guest.
    fs::create_dir(MOUNT)?;
    println!("NIXITH-TRIAL-DEVICE-OK");
    mounted("rw,noatime,nodev,nosuid,noexec", |root| {
        stage(root, images, &cmdline)
    })?;
    busybox(&["blockdev", "--flushbufs", DISK])?;
    mounted("ro,noatime,nodev,nosuid,noexec", |root| {
        check_base(root, images)?;
        for (name, data) in files(images) {
            same(&root.join("B").join(name), data)?;
        }
        same(&root.join("grub/grubenv"), ARMED)
    })?;
    fs::remove_dir(MOUNT)?;
    println!("NIXITH-TRIAL-ARMED confirmed=A trial=B");
    Ok(())
}
