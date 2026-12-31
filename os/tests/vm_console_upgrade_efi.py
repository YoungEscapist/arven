#!/usr/bin/env python3
"""Upgrade a windowed VM exclusively in RAM and prove that only its ESP is replaced."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import json
import mmap
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile

from vm_console_install import (Console, ROOT, blank, efi, first, font, guest, install, login, machine,
                                require, second, shutdown, third, verify)
sys.path.insert(0, str(ROOT / "tools"))
import console_saved as saved
import console_upgrade as change


@contextmanager
def boot(work, args, glyphs, disk, medium=None):
    with machine(work, args.firmware, medium=medium, preview_disk=disk) as (proc, monitor):
        yield Console(proc, monitor, glyphs, work)


def fingerprint(path):
    with path.open("rb") as stream:
        return path.stat().st_ctime_ns, path.stat().st_ino, hashlib.file_digest(stream, "sha256").digest()


def outside_esp(disk):
    with mmap.mmap(disk, 0, access=mmap.ACCESS_READ) as data, memoryview(data) as view:
        sha = hashlib.sha256(view[:1 << 20])
        sha.update(view[129 << 20:])
        return sha.digest()


def run(work, args):
    build = work / "build"
    shutil.copytree(args.new, build / "installer-7.4")
    glyphs = font(work, args.font)
    password = secrets.token_hex(7)
    group = "console-vms"
    source = build / group / "original" / saved.SNAPSHOT
    result = build / group / "copy" / saved.SNAPSHOT
    with ExitStack() as stack:
        disk = efi.new_disk(stack)
        medium = efi.load(args.old, stack, "install")
        with boot(work, args, glyphs, disk, medium) as c:
            install(c, args, password)
        with boot(work, args, glyphs, disk) as c:
            login(c, args, password)
            first(c)
            c.line("off")
            shutdown(c)
        expected = outside_esp(disk)
        with saved.directory(build, "original", create=True) as folder:
            saved.save(folder, disk, change.PREVIOUS[group], None)
    untouched = fingerprint(source)
    change.upgrade(build, "original", "copy", serial=False, check=True)
    require(not result.parent.exists(), "check wrote a VM")
    change.upgrade(build, "original", "copy", serial=False, check=False)
    require(untouched == fingerprint(source), "changed source disk")
    template = json.loads((args.new / "manifest.json").read_bytes())["details"]
    with ExitStack() as stack:
        # Use the independent install verifier's size-sealed test memfd.
        disk = blank(stack)
        with result.open("rb") as stream:
            saved.read_disk(stream, disk, template["esp"]["sha256"])
        require(outside_esp(disk) == expected, "changed GPT, home, password or service state")
        identity = verify(disk, template["system_template"][efi.APP])
        print("PASS original snapshot and every byte outside the EFI partition unchanged", flush=True)
        for step in (second, third):
            with guest(work, args, glyphs, disk) as c:
                login(c, args, password)
                step(c)
                c.line("off")
                shutdown(c)
            require(verify(disk, template["system_template"][efi.APP]) == identity, "changed disk identity")
    require(untouched == fingerprint(source), "changed source after boot")
    print("PASS windowed upgrade, password, files, service, rollback and reboot")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--old", type=Path, default=ROOT / "build/console-rc1/installer-7.4")
    parser.add_argument("--new", type=Path, default=ROOT / "build/installer-7.4")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    parser.set_defaults(bus="virtio", tcg=False, ps2=False)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nx-efi-upgrade-", dir="/dev/shm") as folder:
        run(Path(folder), args)
