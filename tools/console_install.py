#!/usr/bin/env python3
"""Build a self-contained offline UEFI installer and its installed console."""
import argparse
from contextlib import ExitStack
import hashlib
import mmap
import os
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

import console_drivers
import console_efi as console
import diagnostic_input
import image
import make_uefi as efi
import uefi_runtime as vm
import universal_guest as lab


ROOT = console.ROOT
BOOT = ROOT / "boot/console-install"
PROFILE = "c77af29dbdc63de6077fd492e1284c1a11135589163463bddfbebd3dbbd947c6"
ESP_SIZE = 128 << 20


def base(source, stack):
    """Use only the tested terminal archive. Never execute its Python program."""
    info = source.lstat()
    if not 0 < info.st_size <= 256 << 20:
        raise ValueError("unexpected terminal archive size")
    with vm.regular(source, info.st_size) as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != PROFILE:
            raise ValueError("expected the pinned Linux 7.4 terminal profile")
        src.seek(0)
        with zipfile.ZipFile(src) as archive:
            expected = archive.comment
            if not expected.startswith(lab.PROFILES):
                raise ValueError("expected a verified personal package profile")
        src.seek(0)
        meta, _, (kernel, initrd) = lab.load(src, stack, vm.SYSTEM, expected=expected)
        if (image.sha(kernel) != meta["objects"]["kernel"] or image.sha(image.kernel) != image.sha(kernel)
                or os.fstat(src.fileno()).st_ctime_ns != info.st_ctime_ns
                or not os.path.samestat(info, source.lstat())):
            raise ValueError("kernel mismatch or changed console base")
        return initrd


def bundle(root, binary, dest, runtime):
    image.trusted_program(root, binary, dest, runtime=runtime)
    # The loader does not inherit the executable's RPATH for a library
    # declaring its own RUNPATH. Discard build-host search paths in the
    # private copies, including the transitive dependencies of mkfs.
    for lib in sorted((root / "lib" / runtime).iterdir()):
        if image.run("patchelf", "--print-rpath", lib).strip():
            image.run("patchelf", "--remove-rpath", lib)


def script(root, name, dest, serial):
    """Select one fixed terminal for setup, authentication and the user shell."""
    text = (BOOT / name).read_text()
    if name in ("console", "start", "prepare-user"):
        if text.count("@CONSOLE_DEVICE@") != 2:
            raise ValueError(f"unexpected terminal references in {name}")
        text = text.replace("@CONSOLE_DEVICE@", "/dev/ttyS0" if serial else "/dev/tty1")
    if name == "start":
        guard = (BOOT / "serial-guard").read_text() if serial else ""
        if text.count("@SERIAL_GUARD@\n") != 1:
            raise ValueError("missing serial guard slot")
        text = text.replace("@SERIAL_GUARD@\n", guard)
    target = root / dest
    target.write_text(text)
    target.chmod(0o755)


def common(root, role, args):
    for name in ("bin", "etc/nixith", "state"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "state").chmod(0o700)
    (root / "etc/nixith/role").write_text(role + "\n")
    for name, dest in (("init", "init"), ("start", "bin/start-console"), ("final", "bin/final")):
        script(root, name, dest, args.serial)
    bundle(root, args.setup, "bin/console-setup", "setup-lib")
    services = "installed" if role == "system" else "install"
    target = root / "etc/nixith/console-units"
    config = ROOT / f"configs/console/{services}.nith"
    image.run(args.nith, "compile", config, target)
    image.run(args.ninit, "--check", target)
    shutil.copyfile(config, root / "etc/nixith/console.nith")
    return console_drivers.stage(root, image.modules)


def system(work, args):
    root = work / "root"
    common(root, "system", args)
    (root / "etc/hostname").write_text("nixith\n")
    (root / "etc/hosts").write_text("127.0.0.1 localhost nixith\n::1 localhost nixith\n")
    (root / "etc/os-release").write_text('NAME="NixithOS Next"\nPRETTY_NAME="NixithOS Next (console alpha)"\nID=nixith\nVERSION_ID=0\n')
    diagnostic_input.stage(root, image.modules)
    for name in ("prepare-user", "user-session", "console", "end-session"):
        script(root, name, "bin/" + name, args.serial)
    prefix, sep, _ = (ROOT / "boot/user/interactive").read_bytes().partition(b"commands() {")
    if not sep or b"trap '/bin/off" not in prefix:
        raise ValueError("expected the supervised console logout script")
    guide = (BOOT / "interactive").read_bytes()
    if args.serial:
        guide = guide.replace(b"(a preview disk lives only until off)", b"(off saves a named VM)")
    (root / "bin/interactive").write_bytes(prefix + guide)
    for name, path in (("nith", args.nith), ("nixith", args.client)):
        image.trusted_program(root, path, "bin/" + name, runtime="installed")
    if b"run as demo on the installed NixithOS console" not in (root / "bin/nixith").read_bytes():
        raise ValueError("compile the installed edition of the profile client")
    with ExitStack() as stack:
        initrd = console.compress(work, root, prefix=(base(args.profile, stack),))
    hashes = console.build_app(work, initrd, "system", args.grub.absolute(), serial=args.serial)
    print(f"Installed EFI application: {(work / console.APP).stat().st_size} bytes", flush=True)
    esp = efi.fat_partition(work, ESP_SIZE, "NIXITHOS", hashes[console.APP][:8], (console.APP,))
    marker = console.ID_SLOT.encode("ascii")
    with esp.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        offset = data.find(marker)
        if offset < 0 or data.find(marker, offset + 1) != -1:
            raise ValueError("expected exactly one fixed-width EFI identifier slot")
    return esp, offset + len("nixith.id="), hashes


def installer(work, args):
    installed = work / "system"
    installed.mkdir()
    esp, offset, system_hashes = system(installed, args)
    root = work / "root"
    inputs = console.minimal(root, args.busybox, args.ninit)
    storage = common(root, "install", args)
    console.script(root, BOOT / "setup", "bin/setup")
    bundle(root, args.mkfs.resolve(strict=True), "bin/mkfs.ext4", "ext-tools")
    shutil.copyfile(BOOT / "mke2fs.conf", root / "etc/mke2fs.conf")
    template = {"sha256": image.sha(esp), "offset": offset}
    esp.rename(root / "etc/nixith/esp.img")
    (root / "etc/nixith/esp.offset").write_text(str(offset) + "\n")
    print(f"Linux {vm.VERSION}, ninit + {len(inputs)} input and {len(storage)} storage drivers", flush=True)
    initrd = console.compress(work, root)
    hashes = console.build_app(work, initrd, "install", args.grub.absolute(), serial=args.serial)
    if hashes["kernel"] != system_hashes["kernel"]:
        raise ValueError("mismatched console kernels")
    return hashes, dict(profile=PROFILE, system_template=system_hashes, esp=template)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    console.common(parser)
    parser.add_argument("--serial", action="store_true", help="build the QEMU-only ttyS0 edition")
    parser.add_argument("--setup", type=Path, default=ROOT / "build/console-setup")
    parser.add_argument("--client", type=Path, default=ROOT / "build/console-nixith")
    parser.add_argument("--mkfs", type=Path, default=Path(shutil.which("mkfs.ext4") or "/sbin/mkfs.ext4"))
    parser.add_argument("--profile", type=Path, default=ROOT / "build/nixith-terminal-7.4.pyz")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build console media as a normal user")
    os.umask(0o022)
    parent = console.output_dir(args.output)
    # Large scratch files can live on tmpfs. Publish only verified outputs,
    # atomically and without replacing an earlier candidate.
    with tempfile.TemporaryDirectory(prefix="nx-setup-") as tmp, \
            tempfile.TemporaryDirectory(prefix=".publish-", dir=parent) as dest:
        work = Path(tmp).resolve()
        hashes, details = installer(work, args)
        shutil.copyfile(work / console.APP, Path(dest) / console.APP)
        console.publish(Path(dest).resolve(), args.output, "install", hashes, details, serial=args.serial)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        sys.exit(f"installer build: {error}")
