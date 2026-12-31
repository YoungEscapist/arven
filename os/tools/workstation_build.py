"""Assemble the optional Linux 7.4 workstation without modifying the console alpha."""
from pathlib import Path
import os
import stat
import shutil
import subprocess as sp

import console_efi
import image
import online_curl
import online_drivers
import workstation_desktop
import workstation_crypto

ROOT = Path(__file__).resolve().parents[1]


def encrypted(root, *, kernshuffle=False):
    if b"expected a LUKS2 workstation" not in (root / "bin/console-setup").read_bytes():
        raise ValueError("use the dedicated LUKS2 workstation setup tool")
    (root / "etc/nixith/volume").write_text("NX-LUKS2-1\n")
    workstation_crypto.stage(root, kernshuffle=kernshuffle)
    console_efi.script(root, ROOT / "boot/workstation/crypto-drivers", "bin/crypto-drivers")
    console_efi.script(root, ROOT / "boot/workstation/volume-status", "bin/volume-status")


def add(root, args, guide):
    drivers = online_drivers.stage(root, image.modules)
    print("Network modules:", ", ".join(drivers))
    for name in ("net-drivers", "net-dhcp"):
        console_efi.script(root, ROOT / "boot/workstation" / name, "bin/" + name)
    image.trusted_program(root, args.net, "bin/net", runtime="installed")
    (root / "etc/nixith/workstation").write_text("7.4.0\n")
    (root / "etc/os-release").write_text(
        'NAME="NixithOS Next"\nPRETTY_NAME="NixithOS Next (workstation)"\nID=nixith\nVERSION_ID=0\n')
    (root / "etc/resolv.conf").write_text("")
    (root / "etc/nsswitch.conf").write_text("hosts: files dns\n")
    for cmd in ("nslookup", "netstat"):
        (root / ("bin/" + cmd)).symlink_to("busybox")
    online_curl.stage(root)
    workstation_desktop.stage(root)
    if args.kernshuffle:
        console_efi.script(root, ROOT / "boot/workstation/kernshuffle", "bin/kernshuffle")
    environment = b""
    if args.uutils or args.uutils_plan is not None:
        import workstation_uutils
        environment = workstation_uutils.stage(root, extra=args.uutils_extra, plan=args.uutils_plan)
    workstation_desktop.interactive(root, guide, environment)
    return environment


def deduplicate(root):
    """Share only byte-identical copies with the same basename and permissions.

    Loaders still resolve different ABI versions in their private directories.
    This operates only on the newly assembled trusted library trees, before cpio.
    """
    sources = {}
    saved = 0
    for folder in ("installed", "setup-lib", "nixith", "ext-tools", "compositor",
                   "panel", "files", "editor", "foot", "curl", "crypt", "uutils", "access", "brush"):
        directory = root / "lib" / folder
        if not directory.exists():
            continue
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise ValueError(f"expected a real runtime directory: {directory}")
        for path in sorted(directory.iterdir()):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or ".so" not in path.name:
                continue
            key = (path.name, info.st_mode, info.st_size, image.sha(path))
            source = sources.setdefault(key, path)
            if source != path:
                path.unlink()
                path.symlink_to(os.path.relpath(source, path.parent))
                saved += info.st_size
    return saved


def compress(work, root, init=None):
    """Stream a single initramfs with a bounded zstd window for Linux's early decoder."""
    print(f"Shared runtime libraries: {deduplicate(root)} bytes")
    archive = work / "layer.cpio"
    image.cpio(root, archive)
    output = work / "initrd.zst"
    # Reuse common tables across all UTF-8 locales. Keep the installation
    # image's smaller window, since it carries an already compressed EFI file.
    level = ["-16", "--long=25"] if init is not None else ["-10"]
    with output.open("xb") as target, sp.Popen(
            ["zstd", "-q", "--single-thread", *level, "-c"], stdin=sp.PIPE, stdout=target) as process:
        with process.stdin as stream:
            for path in ((archive,) if init is None else (init, archive)):
                with path.open("rb") as src:
                    shutil.copyfileobj(src, stream, 1 << 20)
        if process.wait():
            raise ValueError("could not compress the workstation")
    print(f"Compressed initrd: {output.stat().st_size} bytes", flush=True)
    return output
