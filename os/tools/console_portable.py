"""Preview the Linux 7.4.0 console installer in a disposable, offline x86-64 VM."""
import argparse
import hashlib
import os
import sys
import zipfile
import zlib

import console_runtime as console
import uefi_runtime as vm

MAGIC = b"nixith-console-preview-1 "
SOURCES = ("__main__.py", "console_runtime.py", "uefi_runtime.py")
MANIFEST = "manifest.json"
LIMITS = {**{name: 65536 for name in SOURCES}, MANIFEST: 8192, **vm.SIZES}


def inspect(archive):
    entries = archive.infolist()
    if sorted(row.filename for row in entries) != sorted(LIMITS):
        raise ValueError("unexpected, repeated or missing archive members")
    for row in entries:
        name = row.filename
        if (row.orig_filename != name or row.flag_bits & 1
                or row.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or not 0 < row.file_size <= LIMITS[name] or row.compress_size > LIMITS[name] + 65536
                or (name in vm.SIZES and row.file_size != vm.SIZES[name])):
            raise ValueError(f"unexpected archive entry: {name}")
    # Read the complete small files so their zip CRCs are checked as well.
    for name in SOURCES:
        archive.read(name)
    raw = archive.read(MANIFEST)
    if archive.comment != MAGIC + hashlib.sha256(raw).hexdigest().encode("ascii"):
        raise ValueError("installer manifest checksum mismatch")
    _, hashes, details = console.parse_manifest(raw, "install")
    return hashes, details


def run(stream, *, check, tcg):
    """Stream the disk directly into a sealed memfd. Never extract a host tree."""
    with zipfile.ZipFile(stream) as archive:
        hashes, details = inspect(archive)

        def copy(name, expected, stack):
            with archive.open(name) as source:
                return vm.copy_stream(source, name, expected, stack)

        def medium(stack):
            fd = copy(vm.DISK, hashes[vm.DISK], stack)
            vm.check_gpt(fd, console.ids("install", hashes[console.APP]))
            return fd, details

        def firmware(stack):
            return {name: copy(name, digest, stack) for name, digest in vm.FIRMWARE.items()}

        result = console.preview(medium, firmware, "install", check=check, tcg=tcg)
        if check:
            print(f"Verified installer and firmware, SHA-256 {hashes[vm.DISK]}  disk.raw")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify media and firmware without starting QEMU")
    mode.add_argument("--tcg", action="store_true", help="use CPU emulation even if KVM is available")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user on Linux")
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11):
        parser.error("Linux and Python 3.11 or newer are required")
    with open(sys.argv[0], "rb") as stream:
        return run(stream, check=args.check, tcg=args.tcg)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(f"console preview: {error}")
