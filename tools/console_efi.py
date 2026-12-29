"""Assemble an x86-64 UEFI console as one self-contained EFI executable.

GRUB reads only its own embedded tar. Firmware supplies the input image in
memory, so loading the kernel never needs a filesystem or a disk driver.
"""
import argparse
from contextlib import ExitStack
import gzip
import hashlib
import io
import json
import os
import re
from pathlib import Path
import shutil
import stat
import sys
import tarfile
import tempfile
import uuid

import diagnostic_input
import image
import make_uefi as efi
import uefi_runtime as vm

ROOT = Path(__file__).resolve().parents[1]
APP = "BOOTX64.EFI"
MAX_APP = 112 << 20
ROLES = ("diagnostic", "install", "system")
ID_SLOT = "nixith.id=0123456789abcdef0123456789abcdef"


def parameters(role):
    if role not in ROLES:
        raise ValueError("unexpected console role")
    # Keep VM-only flags and the previous disk installer completely separate.
    return ("console=tty0 quiet loglevel=3 panic=10 rdinit=/init efi=noruntime "
            "module_blacklist=usb_storage,uas " + "nixith." + role + "=1"
            + (" " + ID_SLOT if role == "system" else ""))


def build_app(work, initrd, role, grub):
    kernel = work / "VMLINUX"
    if not 0 < initrd.stat().st_size <= 96 << 20:
        raise ValueError("expected a compressed console initrd of at most 96 MiB")
    shutil.copyfile(image.kernel, kernel)
    if image.kernel_version(kernel) != vm.VERSION:
        raise ValueError("the console needs Linux 7.4.0")
    script = (
        "terminal_output console\n"
        f"echo NixithOS Next   Linux {vm.VERSION}   {role}\n"
        f"linux (memdisk)/VMLINUX {parameters(role)}\n"
        "initrd (memdisk)/INITRD\n"
        "boot\n"
    ).encode()
    with tarfile.open(work / "payload.tar", "w", format=tarfile.USTAR_FORMAT) as tar:
        for name, file in (("boot/grub/grub.cfg", None), ("VMLINUX", kernel), ("INITRD", initrd)):
            entry = tarfile.TarInfo(name)
            entry.mtime = efi.EPOCH
            entry.size = file.stat().st_size if file else len(script)
            with (file.open("rb") if file else io.BytesIO(script)) as stream:
                tar.addfile(entry, stream)
    modules = grub / "lib/grub/x86_64-efi"
    binary = grub / "bin/grub-mkimage"
    required = ("normal", "terminal", "echo", "linux", "boot", "tar", "memdisk")
    if not os.access(binary, os.X_OK) or not all((modules / (name + ".mod")).is_file() for name in required):
        raise ValueError("set EFI_GRUB_ROOT to the trusted x86_64-efi GRUB tools")
    efi.tool([binary, "-O", "x86_64-efi", "-d", modules, "-m", "payload.tar",
              "-p", "(memdisk)/boot/grub", "-o", APP, *required], work)
    app = work / APP
    with app.open("rb") as stream:
        if stream.read(2) != b"MZ" or not kernel.stat().st_size < app.stat().st_size <= MAX_APP:
            raise ValueError("invalid console EFI executable")
    return {"kernel": image.sha(kernel), "initrd": image.sha(initrd), APP: image.sha(app)}


def ids(role, app):
    digest = hashlib.sha256(f"nixith-console-1\n{role}\n{app}\n".encode()).digest()
    return uuid.UUID(bytes=digest[:16], version=4), uuid.UUID(bytes=digest[16:], version=4)


def compress(work, root, *, prefix=()):
    archive = work / "layer.cpio"
    image.cpio(root, archive)
    path = work / "initrd.gz"
    with path.open("xb") as file, gzip.GzipFile(filename="", fileobj=file, mode="wb", compresslevel=6, mtime=0) as out:
        for item in (*prefix, archive):
            with item.open("rb") as stream:
                shutil.copyfileobj(stream, out, 1 << 20)
    return path


def minimal(root, busybox, ninit):
    for name in ("bin", "run", "dev", "proc", "sys", "tmp", "lib/nixith", "etc/nixith"):
        (root / name).mkdir(parents=True, exist_ok=True)
    if "statically linked" not in image.run("file", "-L", busybox):
        raise ValueError("use a static x86-64 BusyBox")
    shutil.copyfile(busybox, root / "bin/busybox")
    (root / "bin/busybox").chmod(0o755)
    (root / "bin/sh").symlink_to("busybox")
    image.trusted_program(root, ninit, "bin/ninit")
    (root / "bin/ninitctl").symlink_to("ninit")
    script(root, "boot/final", "bin/final")
    return diagnostic_input.stage(root, image.modules)


def script(root, source, dest):
    target = root / dest
    shutil.copyfile(ROOT / source, target)
    target.chmod(0o755)


def services(root, source, compiler, manager):
    target = root / "etc/nixith/services"
    image.run(compiler, "compile", ROOT / source, target)
    image.run(manager, "--check", target)


def diagnostic(work, args):
    root = work / "root"
    modules = minimal(root, args.busybox, args.ninit)
    script(root, "boot/diagnostic/init", "init")
    for name in ("keyboard", "end-session"):
        script(root, "boot/diagnostic/" + name, "bin/" + name)
    image.trusted_program(root, args.screen, "bin/diagnostic")
    services(root, "configs/console/diagnostic.nith", args.nith, args.ninit)
    print(f"Linux {vm.VERSION}, ninit + {len(modules)} input drivers, no block drivers")
    return compress(work, root)


def output_dir(output):
    parent = output.parent.resolve(strict=True)
    if os.path.lexists(output) or parent.is_relative_to("/dev") or parent.is_relative_to("/nix"):
        raise ValueError("choose a new output directory outside /dev and /nix")
    return parent


def publish(work, output, role, hashes, extra=None):
    if role not in ("diagnostic", "install"):
        raise ValueError("expected a bootable diagnostic or installer")
    stage = work / "stage"
    stage.mkdir(mode=0o700)
    label = "NX74CHECK" if role == "diagnostic" else "NX74SETUP"
    esp = efi.fat_partition(work, efi.SIZE, label, hashes[APP][:8], (APP,))
    efi.compose_disk(work, stage, esp, "Nixith " + role, ids(role, hashes[APP]))
    (work / APP).rename(stage / APP)
    hashes[vm.DISK] = image.sha(stage / vm.DISK)
    manifest = dict(format="nixith-console-1", system=vm.SYSTEM, version=vm.VERSION, role=role,
                    sha256=hashes, bytes=(stage / APP).stat().st_size, details=extra or {})
    (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    for file in stage.iterdir():
        file.chmod(0o400)
    with ExitStack() as stack:
        load(stage, stack, role)
    image.publish(stage, output)
    print(f"{output}\n{hashes[APP]}  {APP}\n{hashes[vm.DISK]}  {vm.DISK}")


def load(directory, stack, role):
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("use a private directory for this boot image")
    with vm.regular(directory / "manifest.json") as stream:
        data = json.load(stream)
    if (role not in ("diagnostic", "install") or not isinstance(data, dict)
            or data.get("format") != "nixith-console-1" or data.get("system") != vm.SYSTEM
            or data.get("version") != vm.VERSION or data.get("role") != role
            or type(data.get("bytes")) is not int or not 0 < data["bytes"] <= MAX_APP):
        raise ValueError("wrong console manifest or version")
    hashes = data.get("sha256")
    if (not isinstance(hashes, dict) or set(hashes) != {APP, vm.DISK, "kernel", "initrd"}
            or any(not isinstance(s, str) or not re.fullmatch("[0-9a-f]{64}", s) for s in hashes.values())):
        raise ValueError("invalid console digests")
    with vm.regular(directory / APP, data["bytes"]) as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != hashes[APP]:
            raise ValueError("EFI checksum mismatch")
    fd = vm.copy_input(directory / vm.DISK, hashes[vm.DISK], stack)
    vm.check_gpt(fd, ids(role, hashes[APP]))
    return fd


def common(parser):
    parser.add_argument("output", type=Path, help="new directory for the x86-64 console media")
    parser.add_argument("--grub", type=Path, default=Path(os.environ.get("EFI_GRUB_ROOT", "/usr")))
    parser.add_argument("--busybox", type=Path, default=Path(os.environ.get("BUSYBOX", "busybox")))
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    common(parser)
    parser.add_argument("--screen", type=Path, default=ROOT / "build/diagnostic-screen")
    args = parser.parse_args()
    if os.getuid() == 0:
        parser.error("build console media as an ordinary user")
    os.umask(0o022)
    with tempfile.TemporaryDirectory(prefix=".console-", dir=output_dir(args.output)) as tmp:
        work = Path(tmp).resolve()
        initrd = diagnostic(work, args)
        publish(work, args.output, "diagnostic", build_app(work, initrd, "diagnostic", args.grub.absolute()))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"console build: {error}")
