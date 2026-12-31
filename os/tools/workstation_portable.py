#!/usr/bin/env python3
"""NixithOS Next Workstation 7.4.0 · автономный запуск ВМ в QEMU."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import stat
import sys
import zipfile
import zlib

import console_iso as iso
from personal import Once
import uefi_runtime as vm
import workstation


SOURCES = ("__main__.py", "console_runtime.py", "uefi_runtime.py", "console_saved.py",
           "console_iso.py", "workstation.py", "workstation_saved.py",
           "workstation_backup.py", "personal.py")
SUMS = "media.sha256"


def inspect(archive):
    expected = (*SOURCES, SUMS, *vm.FIRMWARE)
    if tuple(archive.namelist()) != expected:
        raise ValueError("unexpected launcher contents")
    for item in archive.infolist():
        size = item.file_size
        if (item.compress_type != zipfile.ZIP_STORED or item.flag_bits or
                (size != vm.SIZES[item.filename] if item.filename in vm.FIRMWARE else not 0 < size <= 65536)):
            raise ValueError(f"unexpected launcher member: {item.filename}")
        if item.filename in vm.FIRMWARE:
            with archive.open(item) as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != vm.FIRMWARE[item.filename]:
                    raise ValueError(f"firmware mismatch: {item.filename}")
        else:
            archive.read(item)  # CRC, including the launcher itself.
    return archive.read(SUMS)


def state(create):
    home = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not home.is_absolute():
        home = Path.home() / ".local/state"
    root = home / "nixith-next"
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not root.exists():
        raise ValueError("нет сохранённой ВМ Workstation")
    return workstation.storage(root, create=create)


def run(program, options):
    with zipfile.ZipFile(program) as archive:
        trusted = inspect(archive)

        def image(stack):
            return iso.read_image(program.parent / "media", stack, iso.WORKSTATION, trusted_sums=trusted)

        def firmware(stack):
            files = {}
            for name, digest in vm.FIRMWARE.items():
                with archive.open(name) as stream:
                    files[name] = vm.copy_stream(stream, name, digest, stack)
            return files

        booting = not options.check and options.backup is None and options.restore_from is None
        if booting and not shutil.which(os.environ.get("QEMU", "qemu-system-x86_64")):
            raise ValueError("нужен qemu-system-x86_64 с GTK. Укажите полный путь в QEMU")
        result = workstation.run(image, firmware, state, name=options.vm, check=options.check,
                                 tcg=options.tcg, network=options.network, desktop=options.desktop,
                                 backup=options.backup, restore_from=options.restore_from)
        if options.check:
            print("Проверены ISO, описание, инструкция и UEFI. ВМ не запускалась.")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--backup", action=Once, type=Path, metavar="NEW.nx",
                      help="сохранить выключенную ВМ в новый файл")
    mode.add_argument("--restore-from", action=Once, type=Path, metavar="FILE.nx",
                      help="восстановить копию под новым именем ВМ")
    mode.add_argument("--check", action="store_true", help="проверить образ и указанную сохранённую ВМ")
    parser.add_argument("--vm", action=Once, metavar="NAME", help="имя сохраняемой ВМ, например studio")
    parser.add_argument("--desktop", action="store_true", help="открыть IWC после входа")
    parser.add_argument("--network", action="store_true", help="подключить Ethernet после установки")
    parser.add_argument("--tcg", action="store_true", help="запуск без KVM")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("запускайте от обычного пользователя без sudo")
    if sys.platform != "linux" or sys.version_info < (3, 11):
        parser.error("нужен Linux с Python 3.11 или новее")
    os.umask(0o077)
    program = Path(sys.argv[0]).absolute()
    info = program.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        parser.error("распакуйте комплект от своего имени в личный каталог")
    return run(program, args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(f"Workstation: {error}")
