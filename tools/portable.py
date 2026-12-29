"""Run the self-contained NixithOS Next demo on Linux without a disk or network."""
import argparse
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
import zipfile
import zlib

import vm_runtime


LIMITS = {"__main__.py": 65536, "vm_runtime.py": 65536, "generation.json": 65536,
          "nit.lock": 1 << 20, "bzImage": 64 << 20, "initrd": 256 << 20}


def memory(archive, name, stack, *, extend=None):
    fd = os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    with archive.open(name) as src, os.fdopen(fd, "wb", closefd=False) as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
        if dst.tell() != archive.getinfo(name).file_size:
            raise ValueError(f"incomplete demo file: {name}")
        if extend is not None:
            dst.flush()
            extend(Path(f"/proc/self/fd/{fd}"), dst)
    os.lseek(fd, 0, os.SEEK_SET)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS,
                fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
    return fd, Path(f"/proc/self/fd/{fd}")


def load(path, stack):
    with zipfile.ZipFile(path) as archive:
        files = archive.infolist()
        if len(files) != len(LIMITS) or {i.filename for i in files} != LIMITS.keys():
            raise ValueError("unexpected demo contents")
        for item in files:
            if (not 0 < item.file_size <= LIMITS[item.filename]
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError(f"unsupported demo entry: {item.filename}")
        meta = json.loads(archive.read("generation.json"))
        kernel_fd, kernel = memory(archive, "bzImage", stack)
        initrd_fd, initrd = memory(archive, "initrd", stack)
        _, lock = memory(archive, "nit.lock", stack)
    vm_runtime.verify(meta, kernel, initrd, lock)
    if meta["system"] not in ({"hostname": name, "desktop": "console", "init": "ninit"}
                              for name in ("nixith", "nixith-cross")):
        raise ValueError("expected the bundled ninit demo")
    return meta, (kernel_fd, initrd_fd), (kernel, initrd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="check the embedded files without starting QEMU")
    mode.add_argument("--tcg", action="store_true", help="use CPU emulation even if KVM is accessible")
    args = parser.parse_args()
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11):
        parser.error("Linux and Python 3.11 or newer are required")
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with ExitStack() as stack:
        meta, descriptors, files = load(sys.argv[0], stack)
        cross = meta["system"]["hostname"] == "nixith-cross"
        note = " · ARM64 via qemu-user" if cross else ""
        print(f"NixithOS Next · Linux {meta['kernel']} · ninit · x86_64{note}")
        if args.check:
            print("Verified bzImage, initrd, nit.lock")
            print("initrd SHA-256", meta["initrd"])
            return
        command = vm_runtime.qemu(*files, interactive=True, software=args.tcg,
                                  memory_mib=1024 if cross else 640)
        if not shutil.which(command[0]):
            parser.error("put qemu-system-x86_64 on PATH or specify its full path in QEMU")
        print("Тестовая ВМ без сети и диска. Консоль root без пароля.")
        print("Справка — commands. Выход — off. Все изменения останутся в памяти до выключения.", flush=True)
        for fd in descriptors:
            os.set_inheritable(fd, True)
        os.execvp(command[0], command)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(f"nixith-demo: {error}")
