"""Build a small, deterministic ISO 9660 directory over the verified UEFI installer."""
import argparse
from contextlib import ExitStack
import errno
import fcntl
import hashlib
import json
import mmap
import os
from pathlib import Path
import stat
import struct
import subprocess as sp
import sys
import tempfile

import console_runtime as console
import console_saved as saved
import personal
import uefi_runtime as vm


ROOT = Path(__file__).resolve().parents[1]
NAME = "NixithOS-Next-7.4-x86_64.iso"
SIZE = vm.SIZES[vm.DISK]
BLOCK = 2048
START = 16 * BLOCK
STOP = 24 * BLOCK
BOOT = vm.OFFSET // BLOCK
ESP_BYTES = SIZE - 2 * vm.OFFSET
LABEL = b"NIXITH_NEXT_74"
DATE = bytes([126, 12, 30, 0, 0, 0, 0])
README = (
    "NixithOS Next - console alpha - x86-64 UEFI - Linux 7.4.0 - ninit\r\n"
    "\r\nBoot this disc in a UEFI VM with 1 GiB RAM and an empty 512 MiB virtual disk.\r\n"
    "Use a dedicated VM without network or host drives. No Secure Boot or legacy BIOS.\r\n"
    "Select the blank virtual disk, set a disposable password and confirm its name.\r\n"
    "After shutdown eject this disc, then boot the VM from the installed disk.\r\n"
    "The account is demo. Use commands for help and off to shut down.\r\n"
    "Storage is not encrypted. This build is for VM testing only.\r\n"
).encode("ascii")


def both(number, width):
    return number.to_bytes(width, "little") + number.to_bytes(width, "big")


def record(name, position, size, *, directory=False, hidden=False):
    data = (b"\0\0" + both(position, 4) + both(size, 4) + DATE
            + bytes([2 if directory else int(hidden), 0, 0]) + both(1, 2) + bytes([len(name)]) + name)
    data += bytes(len(data) % 2)
    return bytes([len(data)]) + data[1:]


def descriptor(kind):
    block = bytearray(BLOCK)
    block[:7] = bytes([kind]) + b"CD001\x01"
    return block


def records():
    # Keep both GPT tables and the FAT partition intact. The ISO and the
    # El Torito entry refer to the same aligned, already built EFI image.
    path_le, path_be, root, catalog, readme = range(19, 24)
    dot = record(b"\0", root, BLOCK, directory=True)
    primary = descriptor(1)
    primary[8:40] = b"LINUX".ljust(32)
    primary[40:72] = LABEL.ljust(32)
    primary[80:88] = both(SIZE // BLOCK, 4)
    primary[120:132] = both(1, 2) + both(1, 2) + both(BLOCK, 2)
    primary[132:140] = both(10, 4)
    struct.pack_into("<I", primary, 140, path_le)
    struct.pack_into(">I", primary, 148, path_be)
    primary[156:190] = dot
    primary[190:813] = b" " * (813 - 190)
    primary[574:702] = b"NIXITHOS NEXT".ljust(128)
    stamp = b"2026123000000000\0"
    primary[813:881] = stamp * 2 + (b"0" * 16 + b"\0") * 2
    primary[881] = 1

    boot = descriptor(0)
    boot[7:39] = b"EL TORITO SPECIFICATION".ljust(32, b"\0")
    struct.pack_into("<I", boot, 71, catalog)
    toc = bytearray(BLOCK)
    toc[:4] = b"\x01\xef\0\0"  # validation entry, EFI platform
    toc[4:28] = LABEL.ljust(24)
    toc[30:32] = b"\x55\xaa"
    struct.pack_into("<H", toc, 28, -sum(struct.unpack_from("<16H", toc)) & 0xffff)
    # UEFI 2.11, ISO-9660 and El Torito. A zero sector count selects the
    # remaining medium. FAT's BPB bounds the partition before the backup GPT.
    struct.pack_into("<BBHBBHI", toc, 32, 0x88, 0, 0, 0, 0, 0, BOOT)
    directory = (dot + record(b"\1", root, BLOCK, directory=True)
                 + record(b"BOOT.CAT;1", catalog, BLOCK)
                 + record(b"EFI.IMG;1", BOOT, ESP_BYTES)
                 # Account for the 33 trailing 512-byte GPT sectors in the
                 # ISO volume too, rounded out to full optical sectors.
                 + record(b"GPTTAIL.BIN;1", SIZE // BLOCK - 9, 9 * BLOCK, hidden=True)
                 + record(b"README.TXT;1", readme, len(README)))
    paths = [struct.pack(order + "BBIHBx", 1, 0, root, 1, 0) for order in ("<", ">")]
    blocks = [primary, boot, descriptor(255), *paths, directory, toc, README]
    if any(len(block) > BLOCK for block in blocks) or len(blocks) * BLOCK != STOP - START:
        raise ValueError("invalid optical layout")
    return b"".join(block.ljust(BLOCK, b"\0") for block in blocks)


def source(directory, stack):
    with vm.regular(directory / "manifest.json") as stream:
        raw = stream.read(8193)
    manifest, hashes, details = console.parse_manifest(raw, "install")
    if "terminal" in manifest:
        raise ValueError("use the regular installer with keyboard and video console")
    fd, actual = console.verified(directory, stack, "install")
    with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as media:
        if actual != details or hashlib.sha256(media).hexdigest() != hashes[vm.DISK]:
            raise ValueError("installer inputs changed")
        if any(media[START:STOP]):
            raise ValueError("installer does not have free space for ISO records")
    return fd, manifest


def checksum(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def read_image(directory, stack):
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("expected a user-owned ISO directory")
    with vm.regular(directory / "BUILD.json") as src:
        try:
            build = json.loads(src.read(8193))
        except RecursionError as exc:
            raise ValueError("unexpected ISO manifest") from exc
    if (not isinstance(build, dict) or set(build) != {"format", "file", "sha256", "installer"}
            or build["format"] != "nixith-console-iso-1" or build["file"] != NAME
            or not console.digest(build["sha256"])):
        raise ValueError("unexpected console ISO manifest")
    manifest, hashes, details = console.parse_manifest(json.dumps(build["installer"]).encode(), "install")
    if "terminal" in manifest:
        raise ValueError("unexpected serial console medium")
    with vm.regular(directory / NAME, SIZE) as src:
        fd = vm.copy_stream(src, vm.DISK, build["sha256"], stack)
    vm.check_gpt(fd, console.ids("install", hashes[console.APP]))
    with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as media, memoryview(media) as view:
        if view[START:STOP] != records():
            raise ValueError("unexpected ISO boot records")
        digest = hashlib.sha256(view[:START])
        digest.update(bytes(STOP - START))
        digest.update(view[STOP:])
        if digest.hexdigest() != hashes[vm.DISK]:
            raise ValueError("ISO does not reproduce the original installer")
    return fd, details


def verify_kit(directory):
    expected = (NAME, "BUILD.json", "README.ru.md")
    if set(os.listdir(directory)) != {*expected, "SHA256SUMS"}:
        raise ValueError("the ISO kit contains missing or extra files")
    with ExitStack() as stack:
        read_image(directory, stack)
    lines = []
    for key in expected:
        path = directory / key
        size = SIZE if key == NAME else path.lstat().st_size
        if key != NAME and not 0 < size <= 64 << 10:
            raise ValueError("bad ISO kit metadata size")
        with vm.regular(path, size) as stream:
            lines.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {key}\n")
    sums = "".join(lines).encode()
    with vm.regular(directory / "SHA256SUMS", len(sums)) as stream:
        if stream.read(len(sums) + 1) != sums:
            raise ValueError("ISO kit checksums do not match")


def write_disc(destination, media, disk):
    """Share unchanged extents when possible. Always validate the staged copy before publishing."""
    with destination.open("xb") as out:
        with vm.regular(media / vm.DISK, SIZE) as src:
            try:
                fcntl.ioctl(out.fileno(), getattr(fcntl, "FICLONE", 0x40049409), src.fileno())
            except OSError as error:
                if error.errno not in (errno.ENOTTY, errno.EXDEV, errno.EINVAL, errno.EOPNOTSUPP, errno.ENOSYS):
                    raise
                # No reflinks, or two different filesystems. Copy the sealed input.
                with mmap.mmap(disk, 0, access=mmap.ACCESS_READ) as raw:
                    out.write(raw)
        out.seek(START)
        out.write(records())
        out.flush()
        os.fsync(out.fileno())


def publish(directory, media):
    parent = directory.parent.resolve(strict=True)
    if os.path.lexists(directory) or any(parent.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix")):
        raise ValueError("choose a new output directory outside device and system paths")
    with ExitStack() as stack:
        disk, manifest = source(media, stack)
        tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=parent, prefix=".iso-"))
        stage = Path(tmp) / "disc"
        stage.mkdir(mode=0o700)
        write_disc(stage / NAME, media, disk)
        digest = checksum(stage / NAME)
        meta = dict(format="nixith-console-iso-1", file=NAME, sha256=digest, installer=manifest)
        (stage / "BUILD.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
        guide = (ROOT / "docs/console-iso.ru.md").read_text()
        (stage / "README.ru.md").write_text(guide)
        outputs = (NAME, "BUILD.json", "README.ru.md")
        sums = "".join(f"{checksum(stage / key)}  {key}\n" for key in outputs)
        (stage / "SHA256SUMS").write_text(sums)
        for file in stage.iterdir():
            file.chmod(0o400)
        verify_kit(stage)
        personal.publish(stage, directory)
    print(f"{digest}  {directory / NAME}")


def command(firmware, medium, disk, *, tcg=False):
    """Reuse the installed VM hardware, adding one read-only ATAPI drive for setup."""
    cmd, fds = console.command(firmware, None, disk, tcg=tcg)
    if medium is not None:
        console.anonymous(medium, vm.DISK, SIZE, console.BOUNDS | fcntl.F_SEAL_WRITE)
        cmd[cmd.index("-name") + 1] = "NixithOS Next - UEFI CD installer"
        cmd += ["-no-reboot", "-drive",
                f"if=none,id=disc,format=raw,media=cdrom,readonly=on,file=/proc/self/fd/{medium}",
                "-device", "ide-cd,drive=disc,bus=ide.1,bootindex=1"]
        fds = (*fds, medium)
    return cmd, fds


def launch(build, *, name, check, tcg):
    """Do not hand paths, writable optical media or host drives to QEMU."""
    if not os.getuid() or not os.geteuid():
        raise ValueError("use the installer as an ordinary user")
    media, firmware = build / "console-iso-7.4", build / "uefi-user"

    def image(stack):
        return read_image(media, stack)

    def boot(medium, disk):
        with ExitStack() as stack:
            fw = {key: vm.copy_input(firmware / key, sha, stack) for key, sha in vm.FIRMWARE.items()}
            cmd, fds = command(fw, medium, disk, tcg=tcg)
            if not check:
                result = sp.run(cmd, pass_fds=fds, stdin=sp.DEVNULL)
                if result.returncode:
                    raise RuntimeError(f"QEMU exited with status {result.returncode}")

    if name is not None:
        return saved.session(build, name, image, boot, check=check)
    with ExitStack() as stack:
        disk = console.new_disk(stack)
        with ExitStack() as stick:
            medium, details = image(stick)
            print(f"NixithOS Next · UEFI CD · Linux {vm.VERSION} · ninit · x86-64", flush=True)
            if not check:
                print("Установите систему на виртуальный vda. Одноразовый диск исчезнет после off.", flush=True)
            boot(medium, disk)
        if check:
            return 0
        if not console.ready(disk, details["esp"]):
            print("Установка отменена. Диск не сохранён.")
            return 1
        print("ISO отключён. Загружаю установленную систему.", flush=True)
        boot(None, disk)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--media", type=Path, default=ROOT / "build/installer-7.4")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build and check a console ISO as a normal user")
    if args.check:
        verify_kit(args.directory)
        print(f"Verified the console ISO and original EFI medium at {args.directory}")
    else:
        publish(args.directory, args.media)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"console ISO: {error}")
