"""Assemble a one-use, read-only virtual USB installer in a private temporary directory."""
from contextlib import ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import shutil
import stat
import tempfile

import image
import installer
import make_uefi as build
import uefi_runtime as vm


@dataclass(frozen=True)
class Medium:
    fd: int
    serial: str
    sha256: str
    payload: str


def prepare(directory, stack):
    """Only the disposable USB image survives on a sealed memfd owned by stack."""
    hashes = vm.manifest(directory, user=True)
    size = vm.SIZES[vm.DISK]
    grub = Path(os.environ.get("EFI_GRUB_ROOT", "/usr")).absolute()
    serial = "NX-" + secrets.token_hex(8)
    with tempfile.TemporaryDirectory(prefix="nixith-install-") as tmp:
        work = Path(tmp).resolve()
        stage = work / "usb"
        stage.mkdir(mode=0o700)
        raw = work / "payload.raw"
        with ExitStack() as source:
            disk = vm.copy_input(directory / vm.DISK, hashes[vm.DISK], source)
            vm.check_layout(disk, hashes)
            with os.fdopen(disk, "rb", closefd=False) as src, raw.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        kernel = image.kernel.resolve(strict=True)
        if not stat.S_ISREG(kernel.lstat().st_mode) or kernel.stat().st_size > 64 << 20:
            raise ValueError("expected a regular Linux 7.4.0 kernel")
        shutil.copyfile(kernel, work / "VMLINUX")
        if image.sha(work / "VMLINUX") != hashes["bzImage"] or image.kernel_version(work / "VMLINUX") != vm.VERSION:
            raise ValueError("installer kernel differs from the Linux 7.4.0 user image")
        root = installer._ramfs(work, raw, serial, hashes[vm.DISK], size=size, uefi=True)
        installer._compress(root, work / "INITRD")
        if (work / "VMLINUX").stat().st_size + (work / "INITRD").stat().st_size > build.SIZE - (8 << 20):
            raise ValueError("installer exceeds the EFI partition")
        (work / build.INSTALL_MARKER).write_text(serial + "\n")
        inputs = {"installer": hashes[vm.DISK], "BOOTX64.EFI": build.loader(grub, work, install=serial),
                  "bzImage": hashes["bzImage"], "initrd": image.sha(work / "INITRD")}
        build.disk(work, stage, inputs)
        path = stage / vm.DISK
        path.chmod(0o400)
        digest = image.sha(path)
        fd = vm.copy_input(path, digest, stack)
        vm.check_layout(fd, inputs)
        return Medium(fd, serial, digest, hashes[vm.DISK])
