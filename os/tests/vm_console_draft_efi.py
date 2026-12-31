#!/usr/bin/env python3
"""Verify the offline GUI-console draft and use the exact exported bytes in an installer plan."""
import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess as sp
import sys
import tempfile

from vm_console_install import ROOT, command, efi, font, install, login, require, shutdown
from vm_console_transfer import fingerprint
from vm_console_upgrade import offline
from vm_console_upgrade_efi import boot
import console_saved as saved


def exercise(work, args):
    # The windowed console has no dependency on the terminal archive.
    build = work / "build"
    shutil.copytree(args.media, build / "installer-7.4")
    shutil.copyfile(ROOT / "preview", work / "preview")
    (work / "tools").mkdir()
    for path in (ROOT / "tools").glob("*.py"):
        if stat.S_ISREG(path.lstat().st_mode):
            shutil.copyfile(path, work / "tools" / path.name)
    glyphs = font(work, args.font)
    password = secrets.token_hex(7)
    with ExitStack() as stack:
        disk = efi.new_disk(stack)
        medium, details = efi.verified(build / "installer-7.4", stack, "install")
        with boot(work, args, glyphs, disk, medium) as c:
            install(c, args, password)
        with boot(work, args, glyphs, disk) as c:
            login(c, args, password)
            require("Draft updated" in command(c, "nixith add jq tree"), "guest could not edit draft")
            checksum = command(c, "busybox sha256sum profile.nith | cut -d ' ' -f1")
            require(len(checksum) == 64, "missing profile checksum")
            c.line("off")
            shutdown(c)
        with saved.directory(build, "desk", create=True) as folder:
            saved.save(folder, disk, details["esp"], None)
    file = build / "console-vms/desk/disk.nx"
    before = fingerprint(file)
    output = work / "мой профиль.nith"
    call = [sys.executable, "-B", "./preview", "installer", "--vm", "desk", "--save-config", output.name]
    code, _ = offline(call, work, {"LANG": "C.UTF-8", "HOME": str(work), "PATH": os.environ["PATH"]})
    require(code == 0, "offline copy from windowed console failed")
    require(stat.S_IMODE(output.stat().st_mode) == 0o600, "draft permissions")
    require(hashlib.sha256(output.read_bytes()).hexdigest() == checksum, "changed draft")
    require(fingerprint(file) == before, "export changed saved VM")
    print("PASS offline export from the windowed installer and a non-ASCII host path", flush=True)
    plan = sp.run([sys.executable, "-B", ROOT / "tools/console_install.py", "--plan", "--profile", args.base,
                   "--first-profile", output], capture_output=True, timeout=90, check=True)
    require(checksum.encode() in plan.stdout and b"+ jq" in plan.stdout and b"+ tree" in plan.stdout,
            "installer did not plan the exact edited draft")
    print("PASS first-login plan uses the exported draft with both new packages")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("media", type=Path)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--base", type=Path, default=ROOT / "build/nixith-terminal-7.4.pyz")
    parser.set_defaults(bus="virtio", tcg=False)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="nx-window-draft-", dir="/dev/shm") as folder:
        exercise(Path(folder), args)
