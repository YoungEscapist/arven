#!/usr/bin/env python3
"""Make a read-only x86-64 firmware boot test from a verified lab or user profile."""
import argparse
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import zipfile
import zlib

import build_inputs as inputs
import image
import uefi_runtime as vm
import universal_guest as lab


OVMF = {"path": "/nix/store/p3g2538ajl2w03vnf4nbvcm3yrdb3f5v-OVMF-202602-fd",
        "nar": "sha256:1dbnjidlqqwvrcgy9ynkjaa43ya2dbj6ga08sw7kq6mnw5f6a7fx"}
OFFSET = vm.OFFSET
SIZE = vm.SIZES[vm.DISK] - 2 * OFFSET
SECTOR = vm.SECTOR
EPOCH = 1735689600
LAB_MARKER = "NX74LAB.ID"
USER_MARKER = "NX74USER.ID"
INSTALL_MARKER = "NX74INST.ID"


def configuration(*, user=False, install=None):
    serial = vm.USER_SERIAL if user else vm.SERIAL
    marker = USER_MARKER if user else LAB_MARKER
    description = " user" if user else ""
    flags = "nixith.test=1 nixith.efi=1"
    if install is not None:
        if user or not re.fullmatch(r"NX-[a-f0-9]{16}", install):
            raise ValueError("invalid disposable EFI installation serial")
        serial, marker, description = install, INSTALL_MARKER, " installer"
        flags = f"nixith.install={serial} nixith.efi=1"
    return f"""\
serial --unit=0 --speed=115200
terminal_input serial
terminal_output serial
smbios --type 1 --get-string 7 --set=nixith_serial
if [ "$nixith_serial" != "{serial}" ]; then
    echo NIXITH-REFUSED-VM-ONLY
    halt
fi
echo NIXITH-UEFI Linux {vm.VERSION}{description}
search --no-floppy --file --set=root /{marker}
linux /VMLINUX console=ttyS0,115200 quiet panic=1 rdinit=/init {flags}
initrd /INITRD
boot
"""


def tool(args, work):
    env = dict(PATH=os.environ.get("PATH", os.defpath), HOME=str(work), TMPDIR=str(work),
               LC_ALL="C", TZ="UTC", SOURCE_DATE_EPOCH=str(EPOCH), MTOOLSRC="/dev/null")
    return sp.check_output(args, cwd=work, env=env, stdin=sp.DEVNULL, timeout=90)


def stage_firmware(folder, work, stage, *, nit, cache, fetch):
    if folder is None:
        obj = inputs.unpack("ovmf", OVMF, nit, cache, fetch, work)
        folder = inputs.component(obj, "FV", directory=True)
    for name, digest in vm.FIRMWARE.items():
        path = inputs.component(folder, name)
        out = stage / name
        if path.stat().st_size != vm.SIZES[name]:
            raise ValueError(f"invalid firmware size: {name}")
        shutil.copyfile(path, out)
        if image.sha(out) != digest:
            raise ValueError(f"unexpected firmware bytes: {name}")


def stage_image(source, work, *, user):
    """Copy only the verified x86-64 payload. Never execute code from a supplied .pyz."""
    key = "profile" if user else "lab"
    names = {f"{vm.SYSTEM}/bzImage", f"{vm.SYSTEM}/initrd"}
    if user:
        names.add(f"{vm.SYSTEM}/profile.cpio")
    info = source.lstat()
    if not 0 < info.st_size <= 256 << 20:
        raise ValueError(f"unexpected {key} size")
    with vm.regular(source, info.st_size) as src:
        if not os.path.samestat(info, os.fstat(src.fileno())):
            raise ValueError(f"{key} changed before opening")
        with zipfile.ZipFile(src) as archive:
            expected = archive.comment
            if not expected.startswith(lab.PROFILES if user else lab.LAB):
                raise ValueError("expected a personal package profile" if user else "expected an editable Nith lab")
            size = sum(item.file_size for item in archive.infolist() if item.filename in names)
            if not 0 < size <= SIZE - (8 << 20):
                raise ValueError("kernel and initrd exceed the EFI partition")
        src.seek(0)
        digest = hashlib.file_digest(src, "sha256").hexdigest()
        src.seek(0)
        with ExitStack() as stack:
            # load verifies the package lock, kernel, base initrd and any selected
            # profile layer. Supplying no store or draft excludes the home transport.
            meta, _, (kernel, initrd) = lab.load(src, stack, vm.SYSTEM, expected=expected)
            if kernel.stat().st_size + initrd.stat().st_size != size:
                raise ValueError("unexpected kernel or initrd size")
            # The generation manifest covers only the base initrd. Bind the disk
            # to the full sealed payload, including the personal profile layer.
            ramdisk = image.sha(initrd) if user else meta["initrd"]
            shutil.copyfile(kernel, work / "VMLINUX")
            shutil.copyfile(initrd, work / "INITRD")
        if image.sha(work / "VMLINUX") != meta["objects"]["kernel"] or image.sha(work / "INITRD") != ramdisk:
            raise ValueError(f"invalid copied {key} generation")
        if (os.fstat(src.fileno()).st_ctime_ns != info.st_ctime_ns
                or not os.path.samestat(info, source.lstat())):
            raise ValueError(f"{key} changed while reading")
    (work / (USER_MARKER if user else LAB_MARKER)).write_text(digest + "\n")
    return {key: digest, "bzImage": meta["objects"]["kernel"], "initrd": ramdisk}


def stage_lab(source, work):
    return stage_image(source, work, user=False)


def stage_profile(source, work):
    if source.suffix != ".pyz":
        raise ValueError("expected a personal profile .pyz")
    return stage_image(source, work, user=True)


def loader(grub, work, *, user=False, install=None):
    modules = grub / "lib/grub/x86_64-efi"
    binary = grub / "bin/grub-mkimage"
    required = ("part_gpt", "fat", "normal", "serial", "terminal", "test", "echo", "smbios",
                "halt", "search", "search_fs_file", "linux", "boot", "tar", "memdisk")
    if not os.access(binary, os.X_OK) or not all((modules / (name + ".mod")).is_file() for name in required):
        raise ValueError("set EFI_GRUB_ROOT to a GRUB installation with matching x86_64-efi modules")
    # The early rescue parser used for -c cannot evaluate conditionals.
    # Run the normal parser against a configuration embedded in this EFI file.
    script = configuration(user=user, install=install).encode()
    with tarfile.open(work / "boot.tar", "w", format=tarfile.USTAR_FORMAT) as tar:
        item = tarfile.TarInfo("boot/grub/grub.cfg")
        item.size = len(script)
        item.mtime = EPOCH
        tar.addfile(item, io.BytesIO(script))
    tool([binary, "-O", "x86_64-efi", "-d", modules, "-m", "boot.tar",
          "-p", "(memdisk)/boot/grub", "-o", "BOOTX64.EFI", *required], work)
    path = work / "BOOTX64.EFI"
    if not 65536 <= path.stat().st_size <= 4 << 20 or path.read_bytes()[:2] != b"MZ":
        raise ValueError("invalid EFI application")
    return image.sha(path)


def empty(path, size):
    with path.open("xb") as file:
        file.truncate(size)


def disk(work, stage, hashes):
    # All partitioning and filesystem tools see freshly created regular files
    # inside a private directory, never a caller-provided device or filename.
    user = "profile" in hashes
    marker = USER_MARKER if user else LAB_MARKER
    label = "NIXITHUSER" if user else "NIXITH74"
    partition = "Nixith User" if user else "Nixith Lab"
    if "installer" in hashes:
        marker, label, partition = INSTALL_MARKER, "NIXITHINST", "Nixith Installer"
        volume = hashes["installer"][:8]
    else:
        volume = hashes["profile" if user else "lab"][:8]
    esp = fat_partition(work, SIZE, label, volume, ("BOOTX64.EFI", marker, "VMLINUX", "INITRD"))
    compose_disk(work, stage, esp, partition, vm.identifiers(hashes))


def fat_partition(work, size, label, volume, files):
    esp = work / "esp.img"
    empty(esp, size)
    tool(["mkfs.fat", "--invariant", "-F", "32", "-s", "2", "-h", str(OFFSET // SECTOR),
          "-n", label, "-i", volume, "esp.img"], work)
    tool(["mmd", "-i", "esp.img", "::/EFI", "::/EFI/BOOT"], work)
    for name in files:
        os.utime(work / name, (EPOCH, EPOCH))
        dest = "::/EFI/BOOT/" + name if name == "BOOTX64.EFI" else "::/" + name
        tool(["mcopy", "-m", "-i", "esp.img", name, dest], work)
        tool(["mcopy", "-i", "esp.img", dest, "readback"], work)
        if image.sha(work / "readback") != image.sha(work / name):
            raise ValueError(f"FAT read-back mismatch: {name}")
        (work / "readback").unlink()
    tool(["fsck.fat", "-n", "esp.img"], work)
    return esp


def compose_disk(work, stage, esp, partition, ids):
    path = stage / vm.DISK
    empty(path, vm.SIZES[vm.DISK])
    guid, part = ids
    start, end = OFFSET // SECTOR, (OFFSET + SIZE) // SECTOR - 1
    tool(["sgdisk", "--clear", f"--disk-guid={guid}", f"--new=1:{start}:{end}",
          "--typecode=1:ef00", f"--change-name=1:{partition}", f"--partition-guid=1:{part}", path], work)
    with path.open("r+b") as output, esp.open("rb") as source:
        output.seek(OFFSET)
        shutil.copyfileobj(source, output, 1 << 20)
        if output.tell() != OFFSET + SIZE:
            raise ValueError("invalid partition size")
    if b"No problems found" not in tool(["sgdisk", "--verify", path], work):
        raise ValueError("invalid GPT")


def build(args):
    output = args.output.absolute()
    parent = output.parent.resolve(strict=True)
    if os.path.lexists(output) or parent.is_relative_to("/nix") or parent.is_relative_to("/dev"):
        raise ValueError("choose a new regular output directory outside /nix and /dev")
    if args.fetch and args.inputs.resolve().is_relative_to("/nix"):
        raise ValueError("choose a cache outside /nix")
    profile = getattr(args, "profile", None)
    user = profile is not None
    if user and args.lab is not None:
        raise ValueError("choose either --lab or --profile")
    with tempfile.TemporaryDirectory(prefix=".uefi-", dir=parent) as tmp:
        work = Path(tmp)
        stage = work / "stage"
        stage.mkdir(mode=0o700)
        if user:
            hashes = stage_profile(profile, work)
        else:
            hashes = stage_lab(args.lab or image.source / "build/nixith-lab-7.4.pyz", work)
        hashes["BOOTX64.EFI"] = loader(args.grub.absolute(), work, user=user)
        stage_firmware(args.firmware, work, stage, nit=args.nit, cache=args.inputs.absolute(), fetch=args.fetch)
        disk(work, stage, hashes)
        hashes.update({name: image.sha(stage / name) for name in vm.SIZES})
        data = dict(format=vm.USER_FORMAT if user else vm.FORMAT, kernel=vm.VERSION, system=vm.SYSTEM, sha256=hashes)
        (stage / "manifest.json").write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
        for path in stage.iterdir():
            path.chmod(0o400)
        with ExitStack() as stack:
            vm.load(stage, stack, user=user)
        image.publish(stage, output)
    kind = "user profile" if user else "lab"
    print(f"UEFI {kind} ready in {output}\n{hashes[vm.DISK]}  disk.raw")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="a new private directory")
    guest = parser.add_mutually_exclusive_group()
    guest.add_argument("--lab", type=Path, metavar="FILE.pyz", help="public lab (default build/nixith-lab-7.4.pyz)")
    guest.add_argument("--profile", type=Path, metavar="FILE.pyz", help="personal packages without a saved home")
    parser.add_argument("--grub", type=Path, default=Path(os.environ.get("EFI_GRUB_ROOT", "/usr")))
    parser.add_argument("--nit", type=Path, default=image.nit / "target/native-cache/release/nit")
    parser.add_argument("--inputs", type=Path, default=image.source / "build/uefi-inputs")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--firmware", type=Path, help="directory with the pinned OVMF_CODE.fd and OVMF_VARS.fd")
    source.add_argument("--fetch", action="store_true", help="download only missing pinned OVMF inputs")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    try:
        build(options)
    except (OSError, ValueError, RuntimeError, EOFError, sp.SubprocessError, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(f"make-uefi: {error}")
