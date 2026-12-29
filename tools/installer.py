#!/usr/bin/env python3
"""Build a guarded Nixith BIOS test CD. No existing installation target is accepted."""
import argparse
import ctypes as C
import hashlib
import json
import lzma
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import tempfile

if __package__:
    from . import disk, image
else:
    import disk
    import image


# Only this VM initramfs can write a disk. The target is fixed and receives no
# pathname from the command line. The flags identify the test, not a secret.
INIT = r"""#!/bin/sh
set -eu
export PATH=/bin
bb() { /bin/busybox "$@"; }
finish() {
    bb sync
    bb poweroff -f
    while true; do bb sleep 1; done
}
stage=mounts
trap 'echo NIXITH-INSTALL-REFUSED "$stage"; finish' EXIT
bb mount -t devtmpfs devtmpfs /dev
bb mount -t proc proc /proc
bb mount -t sysfs sysfs /sys
exec </dev/console >/dev/console 2>&1
stage=firmware
test "$$" = 1
test "$(bb uname -r)" = "7.4.0"
@EFI@
test "$(bb cat /sys/class/dmi/id/sys_vendor)" = "NixithTest"
test "$(bb cat /sys/class/dmi/id/product_name)" = "DisposableVM"
test "$(bb cat /sys/class/dmi/id/product_serial)" = "@SERIAL@"
case " $(bb cat /proc/cmdline) " in
    *" nixith.install=@SERIAL@ "*) ;;
    *) exit 1 ;;
esac
echo NIXITH-INSTALL-VM
stage=drivers
for module in virtio_ring virtio virtio_pci_modern_dev virtio_pci_legacy_dev virtio_pci virtio_blk; do
    bb insmod "/lib/$module.ko"
done
stage=target
test -b /dev/vda
test ! -L /dev/vda
test ! -e /dev/vdb
test "$(bb cat /sys/class/block/vda/ro)" = 0
stage=serial
test "$(bb cat /sys/class/block/vda/serial)" = "@SERIAL@"
stage=size
test "$(bb blockdev --getsize64 /dev/vda)" = "@SIZE@"
stage=not-empty
check() {
    actual=$(bb sha256sum "$1")
    test "$actual" = "$2  $1"
}
check /dev/vda @EMPTY@
stage=payload
test "$(bb stat -c %s /image)" = "@SIZE@"
check /image @DIGEST@
stage=write
echo NIXITH-INSTALL-WRITE
bb dd if=/image of=/dev/vda bs=1M conv=fsync
bb blockdev --flushbufs /dev/vda
stage=readback
check /dev/vda @DIGEST@
echo NIXITH-INSTALL-OK @DIGEST@
trap - EXIT
finish
"""


def _iso(tree, output):
    """Write ISO9660/El Torito via the system libarchive, without an ISO toolchain."""
    lib = C.CDLL(os.environ.get("LIBARCHIVE", "libarchive.so.13"))
    ptr, text, num = C.c_void_p, C.c_char_p, C.c_int

    def bind(name, result, *args):
        f = getattr(lib, "archive_" + name)
        f.argtypes, f.restype = args, result
        return f

    new = bind("write_new", ptr)
    iso9660 = bind("write_set_format_iso9660", num, ptr)
    option = bind("write_set_format_option", num, ptr, text, text, text)
    open_file = bind("write_open_filename", num, ptr, text)
    error = bind("error_string", text, ptr)
    entry_new = bind("entry_new", ptr)
    pathname = bind("entry_set_pathname", None, ptr, text)
    mode = bind("entry_set_mode", None, ptr, C.c_uint)
    size = bind("entry_set_size", None, ptr, C.c_int64)
    header = bind("write_header", num, ptr, ptr)
    write = bind("write_data", C.c_ssize_t, ptr, text, C.c_size_t)
    end = bind("write_finish_entry", num, ptr)
    release = bind("entry_free", None, ptr)
    close = bind("write_close", num, ptr)
    free = bind("write_free", num, ptr)
    archive = new()
    if not archive:
        raise MemoryError("archive_write_new")

    def checked(rc):
        if rc:
            raise OSError(error(archive) or "libarchive ISO write failure")

    try:
        checked(iso9660(archive))
        for name, value in [(b"volume-id", b"NIXITH_TEST"), (b"boot", b"isolinux.bin"),
                            (b"boot-type", b"no-emulation"), (b"boot-load-size", b"4"),
                            (b"boot-info-table", b"1")]:
            checked(option(archive, b"iso9660", name, value))
        checked(open_file(archive, os.fsencode(output)))
        for file in sorted(tree.iterdir()):
            entry = entry_new()
            if not entry:
                raise MemoryError("archive_entry_new")
            try:
                pathname(entry, os.fsencode(file.name))
                mode(entry, stat.S_IFREG | 0o444)
                size(entry, file.stat().st_size)
                checked(header(archive, entry))
                with file.open("rb") as stream:
                    while data := stream.read(1024 * 1024):
                        if write(archive, data, len(data)) != len(data):
                            raise OSError(error(archive) or "short ISO write")
                checked(end(archive))
            finally:
                release(entry)
        checked(close(archive))
    finally:
        free(archive)


def _install_script(serial, digest, *, size, uefi):
    if (size != (128 << 20 if uefi else disk.DISK_SIZE) or not re.fullmatch(r"NX-[a-f0-9]{16}", serial)
            or not re.fullmatch(r"[a-f0-9]{64}", digest)):
        raise ValueError("invalid test disk size, serial or digest")
    empty = hashlib.sha256()
    for _ in range(size // (1 << 20)):
        empty.update(bytes(1 << 20))
    guard = 'test "$(bb cat /sys/firmware/efi/fw_platform_size)" = 64\n' if uefi else ""
    return (INIT.replace("@SERIAL@", serial).replace("@SIZE@", str(size)).replace("@EFI@\n", guard)
            .replace("@EMPTY@", empty.hexdigest()).replace("@DIGEST@", digest))


def _ramfs(work, raw, serial, digest, *, size=disk.DISK_SIZE, uefi=False):
    """Consume only the private staging copy, never the source of a published disk."""
    script = _install_script(serial, digest, size=size, uefi=uefi)
    if (raw != work / "payload.raw" or not stat.S_ISREG(raw.lstat().st_mode)
            or raw.lstat().st_nlink != 1 or raw.stat().st_size != size or image.sha(raw) != digest):
        raise ValueError("invalid private installation payload")
    root = work / "root"
    for name in ("bin", "lib", "sys", "dev", "proc"):
        (root / name).mkdir(parents=True)
    busybox = Path(os.environ["BUSYBOX"])
    if "statically linked" not in image.run("file", "-L", busybox):
        raise ValueError("expected a static BusyBox")
    shutil.copy(busybox, root / "bin/busybox")
    (root / "bin/sh").symlink_to("busybox")
    for name in ("virtio_ring", "virtio", "virtio_pci_modern_dev", "virtio_pci_legacy_dev",
                 "virtio_pci", "virtio_blk"):
        subdir = "block" if name == "virtio_blk" else "virtio"
        source = image.modules / "7.4.0/kernel/drivers" / subdir / (name + ".ko.xz")
        data = lzma.decompress(source.read_bytes())
        if b"vermagic=7.4.0 " not in data:
            raise ValueError(f"{name}: expected Linux 7.4.0 module")
        (root / "lib" / (name + ".ko")).write_bytes(data)
    init = root / "init"
    init.write_text(script)
    init.chmod(0o755)
    raw.rename(root / "image")
    return root


def _compress(root, destination):
    # The kernel can unpack the full CPIO with a larger window than BusyBox
    # xzcat. Keep both generations' shared bytes in one LZMA2 dictionary.
    archive = root.parent / "initrd.cpio"
    image.cpio(root, archive)
    filters = [{"id": lzma.FILTER_LZMA2, "preset": 1, "dict_size": 96 << 20}]
    with archive.open("rb") as stream, lzma.open(
            destination, "wb", filters=filters, check=lzma.CHECK_CRC32) as data:
        shutil.copyfileobj(stream, data, 1 << 20)


def build(stable: Path, candidate: Path, output: Path):
    """Stage an ISO privately and publish only to a new regular file."""
    if os.path.lexists(output):
        raise FileExistsError(f"refusing existing path: {output}")
    syslinux = Path(os.environ["SYSLINUX_DIR"])
    serial = "NX-" + secrets.token_hex(8)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        tree = work / "cd"
        tree.mkdir()
        for directory in (stable, candidate):
            bz = directory / "bzImage"
            if not stat.S_ISREG(bz.lstat().st_mode) or image.kernel_version(bz) != "7.4.0":
                raise ValueError(f"{directory}: expected Linux 7.4.0")
        raw = work / "payload.raw"
        disk.build(stable, candidate, raw, trial=True)
        digest = image.sha(raw)
        initrd = _ramfs(work, raw, serial, digest)
        _compress(initrd, tree / "initrd")
        for name in ("isolinux.bin", "ldlinux.c32"):
            shutil.copyfile(syslinux / name, tree / name)
        kernel = tree / "bzimage"
        shutil.copyfile(stable / "bzImage", kernel)
        if image.kernel_version(kernel) != "7.4.0":
            raise ValueError("expected Linux 7.4.0 for the installer")
        (tree / "isolinux.cfg").write_text(
            "SERIAL 0 115200\nCONSOLE 0\nDEFAULT install\nPROMPT 0\n"
            "LABEL install\n  KERNEL bzimage\n"
            "  APPEND initrd=initrd console=ttyS0,115200 quiet panic=1 rdinit=/init "
            f"nixith.install={serial}\n")
        iso = work / "cd.iso"
        _iso(tree, iso)
        iso.chmod(0o600)
        with iso.open("rb") as stream:
            os.fsync(stream.fileno())
        result = {"sha256": image.sha(iso), "size": iso.stat().st_size,
                  "disk_sha256": digest, "serial": serial}
        os.link(iso, output)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stable", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("output", type=Path, help="new ISO file")
    args = parser.parse_args()
    print(json.dumps(build(args.stable, args.candidate, args.output), sort_keys=True))
