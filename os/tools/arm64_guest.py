"""Run a portable ARM64 console from sealed, anonymous files on Linux."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
import shutil
import sys
import zipfile
import zlib

import arm64_runtime as runtime
from portable import memory


PREFIX = b"nixith-arm64-saved-1 "
PROGRAMS = ("__main__.py", "arm64_runtime.py", "portable.py", "vm_runtime.py")
LIMITS = {**runtime.LIMITS, **dict.fromkeys(PROGRAMS, 65536)}


def load(file, stack, expected=None, *, digest=None):
    with zipfile.ZipFile(file) as archive:
        entries = archive.infolist()
        if len(entries) != len(LIMITS) or {i.filename for i in entries} != LIMITS.keys():
            raise ValueError("unexpected files in this ARM64 demo")
        for item in entries:
            if (not 0 < item.file_size <= LIMITS[item.filename]
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError(f"unsupported ARM64 entry: {item.filename}")
        for name in PROGRAMS:
            source = archive.read(name)
            if expected is not None and source != expected[name]:
                raise ValueError(f"ARM64 launcher changed: {name}")
        data = archive.read("generation.json")
        saved = bool(archive.comment)
        if saved or digest is not None:
            actual = hashlib.sha256(data).hexdigest()
            if archive.comment != PREFIX + actual.encode("ascii") or digest not in (None, actual):
                raise ValueError("saved ARM64 manifest changed")
        meta = json.loads(data)
        kfd, kernel = memory(archive, "Image", stack)
        ifd, initrd = memory(archive, "initrd", stack)
        _, lock = memory(archive, "nit.lock", stack)
    runtime.verify(meta, kernel, initrd, lock, saved=saved)
    return meta, (kfd, ifd), (kernel, initrd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify the files without QEMU")
    mode.add_argument("--tcg", action="store_true", help="use CPU emulation on an ARM64 host too")
    args = parser.parse_args()
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11):
        parser.error("Linux and Python 3.11 or newer are required")
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with ExitStack() as stack:
        meta, descriptors, files = load(sys.argv[0], stack)
        print(f"NixithOS Next · Linux {meta['kernel']} · ninit · {meta['target']}")
        if args.check:
            print("Verified Image, initrd, nit.lock")
            print("initrd SHA-256", meta["sha256"]["initrd"])
            return
        command = runtime.qemu(*files, interactive=True, software=args.tcg)
        if not shutil.which(command[0]):
            parser.error("put qemu-system-aarch64 on PATH or set QEMU_AARCH64")
        print("Тестовая ВМ без сети и диска. Консоль root без пароля.")
        print("Справка — commands. Выход — off. При выключении изменения пропадут.", flush=True)
        for fd in descriptors:
            os.set_inheritable(fd, True)
        os.execvp(command[0], command)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(f"nixith-arm64: {error}")
