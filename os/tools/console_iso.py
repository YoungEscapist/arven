"""Build deterministic ISO 9660 records over a verified UEFI console image."""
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
from typing import NamedTuple

import console_runtime as console
import console_saved as saved
import uefi_runtime as vm


ROOT = Path(__file__).resolve().parents[1]
SIZE = vm.SIZES[vm.DISK]
BLOCK = 2048
START = 16 * BLOCK
STOP = 24 * BLOCK
BOOT = vm.OFFSET // BLOCK
ESP_BYTES = SIZE - 2 * vm.OFFSET
DATE = bytes([127, 1, 1, 0, 0, 0, 0])


class Edition(NamedTuple):
    role: str
    key: str
    name: str
    label: bytes
    guide: str
    readme: bytes


INSTALL = Edition("install", "installer", "Arven-Console-7.4-x86_64.iso",
                  b"ARVEN_BOOT_74", "console-iso.ru.md", (
    "Arven Linux - console alpha - x86-64 UEFI - Linux 7.4.0 - ninit\r\n"
    "\r\nBoot this disc in a UEFI VM with 1 GiB RAM and an empty 512 MiB virtual disk.\r\n"
    "Use a dedicated VM without network or host drives. No Secure Boot or legacy BIOS.\r\n"
    "Select the blank virtual disk, set a disposable password and confirm its name.\r\n"
    "After shutdown eject this disc, then boot the VM from the installed disk.\r\n"
    "The account is demo. Use commands for help and off to shut down.\r\n"
    "Storage is not encrypted. This build is for VM testing only.\r\n"
).encode("ascii"))
DIAGNOSTIC = Edition("diagnostic", "diagnostic", "Arven-Diagnostic-7.4-x86_64.iso",
                     b"ARVEN_CHECK_74", "diagnostic-iso.ru.md", (
    "Arven Linux - RAM hardware check - x86-64 UEFI - Linux 7.4.0 - ninit\r\n"
    "\r\nBoot this disc in a UEFI VM with 1 GiB RAM, a screen and a keyboard.\r\n"
    "No hard disk or network is needed. Leave host drives disconnected.\r\n"
    "Use 1-4 and Enter to inspect this virtual machine. Enter refreshes the page.\r\n"
    "Type off and Enter to shut down. Automatic poweroff after 10 minutes.\r\n"
    "This disc has no installer. It cannot certify hardware support on your host.\r\n"
).encode("ascii"))
WORKSTATION = Edition("install", "workstation", "Arven-Linux-0.1.0-alpha.1-x86_64.iso",
                      b"ARVEN_LINUX_74", "arven-iso.ru.md", (
    "Arven Linux Workstation - x86-64 UEFI - Linux 7.4.0 - ninit\r\n"
    "\r\nBoot in a dedicated VM with a screen, keyboard and an empty virtual disk.\r\n"
    "No Secure Boot or legacy BIOS. Disconnect real disks and host shares.\r\n"
    "The live Brush prompt is ready for manual installation. Type guide en or guide ru.\r\n"
    "Follow each command separately. Use arven-install status for your next step.\r\n"
    "After arven-install boot, run off, eject this CD and boot from the new disk.\r\n"
    "Data and home use LUKS2. The UEFI boot partition is not encrypted.\r\n"
    "Set a demo login password and a different disk passphrase (16-128 US ASCII characters).\r\n"
    "Unlock the disk before login. No recovery key. Type commands or desktop after login.\r\n"
    "Network is optional. Only attach a trusted adapter. VM testing only.\r\n"
).encode("ascii"))
NAME = INSTALL.name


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


def records(edition=INSTALL):
    # Keep both GPT tables and the FAT partition intact. The ISO and the
    # El Torito entry refer to the same aligned, already built EFI image.
    path_le, path_be, root, catalog, readme = range(19, 24)
    dot = record(b"\0", root, BLOCK, directory=True)
    primary = descriptor(1)
    primary[8:40] = b"LINUX".ljust(32)
    primary[40:72] = edition.label.ljust(32)
    primary[80:88] = both(SIZE // BLOCK, 4)
    primary[120:132] = both(1, 2) + both(1, 2) + both(BLOCK, 2)
    primary[132:140] = both(10, 4)
    struct.pack_into("<I", primary, 140, path_le)
    struct.pack_into(">I", primary, 148, path_be)
    primary[156:190] = dot
    primary[190:813] = b" " * (813 - 190)
    primary[574:702] = b"ARVEN LINUX".ljust(128)
    stamp = b"2027010100000000\0"
    primary[813:881] = stamp * 2 + (b"0" * 16 + b"\0") * 2
    primary[881] = 1

    boot = descriptor(0)
    boot[7:39] = b"EL TORITO SPECIFICATION".ljust(32, b"\0")
    struct.pack_into("<I", boot, 71, catalog)
    toc = bytearray(BLOCK)
    toc[:4] = b"\x01\xef\0\0"  # validation entry, EFI platform
    toc[4:28] = edition.label.ljust(24)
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
                 + record(b"README.TXT;1", readme, len(edition.readme)))
    paths = [struct.pack(order + "BBIHBx", 1, 0, root, 1, 0) for order in ("<", ">")]
    blocks = [primary, boot, descriptor(255), *paths, directory, toc, edition.readme]
    if any(len(block) > BLOCK for block in blocks) or len(blocks) * BLOCK != STOP - START:
        raise ValueError("invalid optical layout")
    return b"".join(block.ljust(BLOCK, b"\0") for block in blocks)


def check_edition(manifest, edition):
    if "terminal" in manifest:
        raise ValueError("unexpected serial console medium")
    expected = "workstation" if edition == WORKSTATION else None
    if manifest.get("edition") != expected:
        raise ValueError("wrong workstation or console edition")
    if "kernshuffle" in manifest:
        kb = manifest["kernshuffle"]
        hashes = {"source", "profile", "config", "base", "kernel", "modules", "initcalls", "map"}
        if (edition != WORKSTATION or not isinstance(kb, dict)
                or set(kb) != hashes | {"initrd_offset", "initrd_bytes"}
                or not all(console.digest(kb[key]) for key in hashes)
                or kb["kernel"] == kb["base"] or kb["kernel"] != manifest["sha256"]["kernel"]
                or type(kb["initrd_offset"]) is not int or type(kb["initrd_bytes"]) is not int
                or not 512 <= kb["initrd_offset"] < 128 << 20 or not 0 < kb["initrd_bytes"] <= 96 << 20
                or kb["initrd_offset"] + kb["initrd_bytes"] > 128 << 20):
            raise ValueError("invalid KernShuffle metadata")
    if "coreutils" in manifest and (edition != WORKSTATION or manifest["coreutils"] != "uutils-0.13.0"):
        raise ValueError("unknown workstation coreutils")
    if edition == WORKSTATION and "first_profile" in manifest:
        profile = manifest["first_profile"]
        if (not isinstance(profile, dict) or set(profile) != {"activation", "bytes", "sha256"}
                or profile["activation"] != "review" or not console.digest(profile["sha256"])
                or type(profile["bytes"]) is not int or not 0 < profile["bytes"] <= 2 << 20):
            raise ValueError("invalid first-login profile metadata")


def source(directory, stack, edition):
    with vm.regular(directory / "manifest.json") as stream:
        raw = stream.read(8193)
    manifest, hashes, details = console.parse_manifest(raw, edition.role)
    check_edition(manifest, edition)
    fd, actual = console.verified(directory, stack, edition.role)
    with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as media:
        if actual != details or hashlib.sha256(media).hexdigest() != hashes[vm.DISK]:
            raise ValueError("console inputs changed")
        if any(media[START:STOP]):
            raise ValueError("image does not have free space for ISO records")
    return fd, manifest


def checksum(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def read_image(directory, stack, edition=INSTALL, *, complete=False, trusted_sums=None):
    complete = complete or trusted_sums is not None
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("expected a user-owned ISO directory")
    if complete:
        required = {edition.name, "BUILD.json", "README.ru.md", "SHA256SUMS"}
        if set(os.listdir(directory)) != required:
            raise ValueError("the ISO kit contains missing or extra files")
    with vm.regular(directory / "BUILD.json") as src:
        raw = src.read(8193)
        try:
            build = json.loads(raw)
        except RecursionError as exc:
            raise ValueError("unexpected ISO manifest") from exc
    if (not isinstance(build, dict) or set(build) != {"format", "file", "sha256", edition.key}
            or build["format"] != "nixith-console-iso-1" or build["file"] != edition.name
            or not console.digest(build["sha256"])):
        raise ValueError("unexpected console ISO manifest")
    manifest, hashes, details = console.parse_manifest(json.dumps(build[edition.key]).encode(), edition.role)
    check_edition(manifest, edition)
    with vm.regular(directory / edition.name, SIZE) as src:
        fd = vm.copy_stream(src, vm.DISK, build["sha256"], stack)
    vm.check_gpt(fd, console.ids(edition.role, hashes[console.APP]))
    with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as media, memoryview(media) as view:
        if view[START:STOP] != records(edition):
            raise ValueError("unexpected ISO boot records")
        digest = hashlib.sha256(view[:START])
        digest.update(bytes(STOP - START))
        digest.update(view[STOP:])
        if digest.hexdigest() != hashes[vm.DISK]:
            raise ValueError(f"ISO does not reproduce the original {edition.key}")
    if complete:
        checked = verify_checksums(directory, edition, raw, build["sha256"])
        if trusted_sums is not None and checked != trusted_sums:
            raise ValueError("the ISO kit differs from the reviewed release")
    if "kernshuffle" in manifest:
        details = dict(details, kernshuffle=manifest["kernshuffle"])
    return fd, details


def verify_kit(directory, edition=INSTALL):
    with ExitStack() as stack:
        read_image(directory, stack, edition, complete=True)


def verify_checksums(directory, edition, manifest, digest):
    """Compare the exact manifest bytes and the digest verified by copy_stream.

    Reopening the paths here could validate a second image instead of the
    sealed copy about to be passed to QEMU.
    """
    guide = directory / "README.ru.md"
    size = guide.lstat().st_size
    if not 0 < size <= 64 << 10:
        raise ValueError("bad ISO kit metadata size")
    with vm.regular(guide, size) as stream:
        readme = stream.read(size + 1)
    if len(readme) != size:
        raise ValueError("ISO guide changed during reading")
    sums = (f"{digest}  {edition.name}\n"
            f"{hashlib.sha256(manifest).hexdigest()}  BUILD.json\n"
            f"{hashlib.sha256(readme).hexdigest()}  README.ru.md\n").encode()
    with vm.regular(directory / "SHA256SUMS", len(sums)) as stream:
        if stream.read(len(sums) + 1) != sums:
            raise ValueError("ISO kit checksums do not match")
    return sums


def write_disc(destination, media, disk, edition):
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
        out.write(records(edition))
        out.flush()
        os.fsync(out.fileno())


def kit_guide(edition, manifest):
    guide = (ROOT / "docs" / edition.guide).read_text()
    if edition == WORKSTATION and "kernshuffle" in manifest:
        tag = manifest["kernshuffle"]["kernel"][:16]
        guide += (
            "\n## Экспериментальная сборка KernShuffle\n\n"
            f"Перелинкованное ядро Linux 7.4.0, идентификатор `{tag}`. После входа "
            "проверьте `kernshuffle status` и `uname -r`. В этом ISO сохраняется один "
            "проверенный вариант ядра. Для следующей перестановки нужен отдельный "
            "комплект сборки на хосте. Сохраняйте исходный ISO вместе с резервной копией.\n"
        )
    if edition == WORKSTATION and "coreutils" in manifest:
        guide += (
            "\n## Версия с uutils\n\n"
            "В обычной консоли и в Foot доступны команды uutils 0.13.0. Проверьте "
            "`cat --version` и `cat /etc/nixith/coreutils`. Команда `uutils --list` показывает "
            "все подкоманды. Ранний запуск и режим `safe` сохраняют штатные команды. "
            "При запуске через `./preview` укажите `--kit` с каталогом этого ISO и отдельное имя ВМ.\n"
        )
    if edition == WORKSTATION and edition.guide == "arven-iso.ru.md":
        return guide
    if edition != WORKSTATION or "first_profile" not in manifest:
        return guide
    # Keep the distribution independent of the builder's directory and name.
    example = "./preview workstation --kit build/workstation-local"
    marker = "В подготовленном проекте выполните от обычного пользователя"
    if (guide.count(marker) != 1 or guide.count("./preview workstation --check") != 1
            or guide.count("./preview workstation --vm studio") != 2):
        raise ValueError("workstation launch instructions changed")
    note = (
        "В этот комплект включён начальный профиль Nith. После первого обычного входа "
        "`view` покажет исходный текст, Enter оставит черновик, `apply` применит программы "
        "и службы от имени `demo`. Выбор появится до открытия рабочего стола.\n\n"
        "В примерах замените `build/workstation-local` на каталог с этим комплектом. "
        "Для него используйте отдельное имя ВМ. Сохраняйте все четыре файла вместе.\n\n"
    )
    return (guide.replace(marker, note + marker)
            .replace("./preview workstation --check", example + " --check")
            .replace("./preview workstation --vm studio", example + " --vm personal")
            .replace("studio", "personal"))


def publish(directory, media, edition=INSTALL):
    import personal
    parent = directory.parent.resolve(strict=True)
    if os.path.lexists(directory) or any(parent.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix")):
        raise ValueError("choose a new output directory outside device and system paths")
    with ExitStack() as stack:
        disk, manifest = source(media, stack, edition)
        tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=parent, prefix=".iso-"))
        stage = Path(tmp) / "disc"
        stage.mkdir(mode=0o700)
        write_disc(stage / edition.name, media, disk, edition)
        digest = checksum(stage / edition.name)
        meta = {"format": "nixith-console-iso-1", "file": edition.name, "sha256": digest, edition.key: manifest}
        (stage / "BUILD.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
        (stage / "README.ru.md").write_text(kit_guide(edition, manifest))
        outputs = (edition.name, "BUILD.json", "README.ru.md")
        sums = "".join(f"{checksum(stage / key)}  {key}\n" for key in outputs)
        (stage / "SHA256SUMS").write_text(sums)
        for file in stage.iterdir():
            file.chmod(0o400)
        verify_kit(stage, edition)
        personal.publish(stage, directory)
    print(f"{digest}  {directory / edition.name}")


def attach_cd(cmd, fds, medium):
    console.anonymous(medium, vm.DISK, SIZE, console.BOUNDS | fcntl.F_SEAL_WRITE)
    cmd += ["-drive", f"if=none,id=disc,format=raw,media=cdrom,readonly=on,file=/proc/self/fd/{medium}",
            "-device", "ide-cd,drive=disc,bus=ide.1,bootindex=1"]
    return cmd, (*fds, medium)


def command(firmware, medium, disk, *, tcg=False):
    """Reuse the installed VM hardware, adding one read-only ATAPI drive for setup."""
    cmd, fds = console.command(firmware, None, disk, tcg=tcg)
    if medium is not None:
        cmd[cmd.index("-name") + 1] = "Arven Linux - UEFI CD installer"
        cmd.append("-no-reboot")
        return attach_cd(cmd, fds, medium)
    return cmd, fds


def diagnostic_command(firmware, medium, *, ps2=False, tcg=False):
    """Keyboard, VGA and a sealed CD only. No target, user VM or saved disk."""
    cmd, fds = console.hardware(firmware, None, ps2=ps2, tcg=tcg)
    cmd[cmd.index("-display") + 1] = "gtk,gl=off"
    cmd += ["-name", "Arven Linux - hardware check in RAM"]
    return attach_cd(cmd, fds, medium)


def run_command(cmd, fds, check):
    if not check:
        result = sp.run(cmd, pass_fds=fds, stdin=sp.DEVNULL)
        if result.returncode:
            raise RuntimeError(f"QEMU exited with status {result.returncode}")


def diagnose(build, *, check, tcg):
    if not os.getuid() or not os.geteuid():
        raise ValueError("use the hardware check as an ordinary user")
    with ExitStack() as stack:
        cd, _ = read_image(build / "diagnostic-iso-7.4", stack, DIAGNOSTIC)
        fw = {key: vm.copy_input(build / "uefi-user" / key, sha, stack) for key, sha in vm.FIRMWARE.items()}
        cmd, fds = diagnostic_command(fw, cd, tcg=tcg)
        print(f"Arven Linux · UEFI CD · Linux {vm.VERSION} · ninit · x86-64 · RAM", flush=True)
        if not check:
            print("Диагностика ВМ без диска. Страницы 1–4, ввод с Enter, выход по off.", flush=True)
        run_command(cmd, fds, check)
    return 0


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
            run_command(cmd, fds, check)

    if name is not None:
        return saved.session(build, name, image, boot, check=check)
    with ExitStack() as stack:
        disk = console.new_disk(stack)
        with ExitStack() as stick:
            medium, details = image(stick)
            print(f"Arven Linux · UEFI CD · Linux {vm.VERSION} · ninit · x86-64", flush=True)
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
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--diagnostic", action="store_true", help="use only the diskless hardware check image")
    kind.add_argument("--workstation", action="store_true", help="use the workstation installer")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--media", type=Path)
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build and check a console ISO as a normal user")
    edition = DIAGNOSTIC if args.diagnostic else WORKSTATION if args.workstation else INSTALL
    if args.check:
        verify_kit(args.directory, edition)
        print(f"Verified {edition.key} ISO and original EFI medium at {args.directory}")
    else:
        base = "workstation-media" if args.workstation else edition.key
        media = args.media or ROOT / f"build/{base}-7.4"
        publish(args.directory, media, edition)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"console ISO: {error}")
