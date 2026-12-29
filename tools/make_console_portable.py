#!/usr/bin/env python3
"""Pack a checked console installer and private firmware into one Linux zipapp."""
import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import zipfile

import console_portable as window
import console_runtime as console
import uefi_runtime as vm
from personal import publish


TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent


def member(name):
    item = zipfile.ZipInfo(name, (2025, 1, 1, 0, 0, 0))
    item.create_system = 3
    item.external_attr = (stat.S_IFREG | 0o400) << 16
    item.compress_type = zipfile.ZIP_DEFLATED
    return item


def pack(staged, media, firmware, *, serial=False):
    if serial:
        import console_tty as portable
    else:
        portable = window
    with ExitStack() as stack:
        disk, details = console.verified(media, stack, "install")
        with vm.regular(media / portable.MANIFEST) as manifest:
            raw = manifest.read(8193)
        data, hashes, current = console.parse_manifest(raw, "install")
        if data.get("terminal") != ("ttyS0" if serial else None):
            raise ValueError("choose a launcher matching this console edition")
        if current != details:
            raise ValueError("console metadata changed during packaging")
        files = {vm.DISK: disk, **{name: vm.copy_input(firmware / name, digest, stack)
                                  for name, digest in vm.FIRMWARE.items()}}
        with zipfile.ZipFile(staged, "x", allowZip64=False) as archive:
            archive.comment = portable.MAGIC + hashlib.sha256(raw).hexdigest().encode("ascii")
            entry = "console_tty.py" if serial else "console_portable.py"
            for name in portable.SOURCES:
                source = entry if name == "__main__.py" else name
                archive.writestr(member(name), (TOOLS / source).read_bytes())
            archive.writestr(member(portable.MANIFEST), raw)
            for name, fd in files.items():
                with os.fdopen(fd, "rb", closefd=False) as source, archive.open(member(name), "w") as out:
                    shutil.copyfileobj(source, out, length=1 << 20)
        # Re-read the completed archive using the local trusted loader. Never
        # run a Python module sourced from an input image during the build.
        with staged.open("rb") as stream:
            portable.run(stream, check=True, tcg=False)
        return hashes[vm.DISK]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path)
    parser.add_argument("--serial", action="store_true", help="pack the terminal edition without GTK")
    parser.add_argument("--media", type=Path)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build the preview as a normal user")
    dest = args.output
    parent = dest.parent.resolve(strict=True)
    if (dest.suffix != ".pyz" or os.path.lexists(dest) or parent.is_relative_to("/dev")
            or parent.is_relative_to("/nix") or parent.is_relative_to("/proc") or parent.is_relative_to("/sys")):
        parser.error("choose a new regular .pyz in a writable output directory")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix=".installer-", dir=parent) as tmp:
        staged = Path(tmp) / "preview.pyz"
        media = args.media or ROOT / ("build/installer-tty-7.4" if args.serial else "build/installer-7.4")
        pack(staged, media, args.firmware, serial=args.serial)
        staged.chmod(0o400)
        with staged.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        publish(staged, dest)
    print(f"{digest}  {dest}")
    print(f"{dest.stat().st_size} bytes")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        sys.exit(f"package console preview: {error}")
