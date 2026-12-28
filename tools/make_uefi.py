#!/usr/bin/env python3
"""Make a read-only x86-64 firmware boot test from the verified public lab."""
import argparse
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import zipfile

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
CONFIG = f"""\
serial --unit=0 --speed=115200
terminal_input serial
terminal_output serial
smbios --type 1 --get-string 7 --set=nixith_serial
if [ "$nixith_serial" != "{vm.SERIAL}" ]; then
    echo NIXITH-REFUSED-VM-ONLY
    halt
fi
echo NIXITH-UEFI Linux {vm.VERSION}
search --no-floppy --file --set=root /NX74LAB.ID
linux /VMLINUX console=ttyS0,115200 quiet panic=1 rdinit=/init nixith.test=1 nixith.efi=1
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


def stage_lab(source, work):
    # Read the launcher as data. Never execute a supplied .pyz.
    with vm.regular(source, source.lstat().st_size) as src:
        if not 0 < os.fstat(src.fileno()).st_size <= 256 << 20:
            raise ValueError("unexpected lab size")
        with zipfile.ZipFile(src) as archive:
            if not archive.comment.startswith(lab.LAB):
                raise ValueError("expected an editable Nith lab")
            lab.inspect(archive)
        src.seek(0)
        digest = hashlib.file_digest(src, "sha256").hexdigest()
        src.seek(0)
        with ExitStack() as stack:
            meta, _, (kernel, initrd) = lab.load(src, stack, vm.SYSTEM)
            if kernel.stat().st_size + initrd.stat().st_size > SIZE - (8 << 20):
                raise ValueError("kernel and initrd exceed the lab partition")
            shutil.copyfile(kernel, work / "VMLINUX")
            shutil.copyfile(initrd, work / "INITRD")
        if image.sha(work / "VMLINUX") != meta["objects"]["kernel"] or image.sha(work / "INITRD") != meta["initrd"]:
            raise ValueError("invalid copied lab generation")
    (work / "NX74LAB.ID").write_text(digest + "\n")
    return {"lab": digest, "bzImage": meta["objects"]["kernel"], "initrd": meta["initrd"]}


def loader(grub, work):
    modules = grub / "lib/grub/x86_64-efi"
    binary = grub / "bin/grub-mkimage"
    required = ("part_gpt", "fat", "normal", "serial", "terminal", "test", "echo", "smbios",
                "halt", "search", "search_fs_file", "linux", "boot", "tar", "memdisk")
    if not os.access(binary, os.X_OK) or not all((modules / (name + ".mod")).is_file() for name in required):
        raise ValueError("set EFI_GRUB_ROOT to a GRUB installation with matching x86_64-efi modules")
    # The early rescue parser used for -c cannot evaluate conditionals.
    # Run the normal parser against a configuration embedded in this EFI file.
    script = CONFIG.encode()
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
    esp = work / "esp.img"
    empty(esp, SIZE)
    tool(["mkfs.fat", "--invariant", "-F", "32", "-s", "2", "-h", str(OFFSET // SECTOR),
          "-n", "NIXITH74", "-i", hashes["lab"][:8], "esp.img"], work)
    tool(["mmd", "-i", "esp.img", "::/EFI", "::/EFI/BOOT"], work)
    for name in ("BOOTX64.EFI", "NX74LAB.ID", "VMLINUX", "INITRD"):
        os.utime(work / name, (EPOCH, EPOCH))
        dest = "::/EFI/BOOT/" + name if name == "BOOTX64.EFI" else "::/" + name
        tool(["mcopy", "-m", "-i", "esp.img", name, dest], work)
        tool(["mcopy", "-i", "esp.img", dest, "readback"], work)
        if image.sha(work / "readback") != image.sha(work / name):
            raise ValueError(f"FAT read-back mismatch: {name}")
        (work / "readback").unlink()
    tool(["fsck.fat", "-n", "esp.img"], work)
    path = stage / vm.DISK
    empty(path, vm.SIZES[vm.DISK])
    guid, part = vm.identifiers(hashes)
    start, end = OFFSET // SECTOR, (OFFSET + SIZE) // SECTOR - 1
    tool(["sgdisk", "--clear", f"--disk-guid={guid}", f"--new=1:{start}:{end}",
          "--typecode=1:ef00", "--change-name=1:Nixith Lab", f"--partition-guid=1:{part}", path], work)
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
    with tempfile.TemporaryDirectory(prefix=".uefi-", dir=parent) as tmp:
        work = Path(tmp)
        stage = work / "stage"
        stage.mkdir(mode=0o700)
        hashes = stage_lab(args.lab, work)
        hashes["BOOTX64.EFI"] = loader(args.grub.absolute(), work)
        stage_firmware(args.firmware, work, stage, nit=args.nit, cache=args.inputs.absolute(), fetch=args.fetch)
        disk(work, stage, hashes)
        hashes.update({name: image.sha(stage / name) for name in vm.SIZES})
        data = dict(format=vm.FORMAT, kernel=vm.VERSION, system=vm.SYSTEM, sha256=hashes)
        (stage / "manifest.json").write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
        for path in stage.iterdir():
            path.chmod(0o400)
        with ExitStack() as stack:
            vm.load(stage, stack)
        image.publish(stage, output)
    print(f"UEFI lab ready in {output}\n{hashes[vm.DISK]}  disk.raw")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="a new private directory")
    parser.add_argument("--lab", type=Path, default=image.source / "build/nixith-lab-7.4.pyz")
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
    except (OSError, ValueError, RuntimeError, EOFError, RecursionError, sp.SubprocessError, zipfile.BadZipFile) as error:
        sys.exit(f"make-uefi: {error}")
