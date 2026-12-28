"""Start a previously boot-tested Linux 7.4 VM without its build tree."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
import shutil
import sys
import zipfile
import zlib

import portable
import vm_runtime


LIMITS = {**portable.LIMITS, "portable.py": 65536, "initrd": 320 << 20}
PREFIX = b"nixith-vm-1 "


def load(file, stack, expected=None, programs=None):
    """Check the packed bytes and seal exactly the files QEMU will open."""
    with zipfile.ZipFile(file) as archive:
        entries = archive.infolist()
        if len(entries) != len(LIMITS) or {i.filename for i in entries} != LIMITS.keys():
            raise ValueError("unexpected files in this VM archive")
        for item in entries:
            if (not 0 < item.file_size <= LIMITS[item.filename]
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError(f"unsupported VM entry: {item.filename}")
        for name in LIMITS:
            if name.endswith(".py"):
                source = archive.read(name)
                if programs is not None and programs.get(name) != source:
                    raise ValueError(f"VM launcher changed: {name}")
        data = archive.read("generation.json")
        digest = hashlib.sha256(data).hexdigest()
        if archive.comment != PREFIX + digest.encode("ascii") or expected not in (None, digest):
            raise ValueError("saved generation manifest changed")
        meta = json.loads(data)
        kfd, kernel = portable.memory(archive, "bzImage", stack)
        ifd, initrd = portable.memory(archive, "initrd", stack)
        _, lock = portable.memory(archive, "nit.lock", stack)
    vm_runtime.verify(meta, kernel, initrd, lock)
    return meta, digest, (kfd, ifd), (kernel, initrd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify the snapshot without QEMU")
    mode.add_argument("--tcg", action="store_true", help="use CPU emulation without KVM")
    args = parser.parse_args()
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11):
        parser.error("Linux and Python 3.11 or newer are required")
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with ExitStack() as stack:
        meta, digest, descriptors, files = load(sys.argv[0], stack)
        system = meta["system"]
        print(f"{system['hostname']} · Linux {meta['kernel']} · {system['init']} · {system['desktop']}")
        if args.check:
            print("Verified bzImage, initrd, nit.lock")
            print("Generation SHA-256", digest)
            return
        command = vm_runtime.qemu(*files, interactive=True, software=args.tcg)
        if not shutil.which(command[0]):
            parser.error("put qemu-system-x86_64 on PATH or set QEMU")
        print("Тестовая ВМ без сети и диска. Консоль root без пароля. Выход — off.", flush=True)
        for fd in descriptors:
            os.set_inheritable(fd, True)
        os.execvp(command[0], command)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(f"nixith-vm: {error}")
