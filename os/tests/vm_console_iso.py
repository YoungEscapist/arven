#!/usr/bin/env python3
"""Boot the hybrid installer via a read-only ATAPI drive, then boot without it."""
from contextlib import ExitStack
from pathlib import Path
import os
import secrets

from vm_console_install import (Console, blank, entry, first, font, guest, install, login, machine,
                                require, second, shutdown, third, verify)
import console_iso as iso
import console_runtime as console
import console_saved as saved


def check_optical(proc, *, present):
    args = Path(f"/proc/{proc.pid}/cmdline").read_bytes().decode().rstrip("\0").split("\0")

    def options(key):
        return [v for k, v in zip(args, args[1:]) if k == key]

    disks = [d.split(",") for d in options("-drive")]
    require(len(disks) == (4 if present else 3), "wrong number of drives")
    for d in disks:
        path, = [v[5:] for v in d if v.startswith("file=")]
        require(path.startswith("/proc/self/fd/") and path[14:].isdigit(), "host disk path")
        link = os.readlink(f"/proc/{proc.pid}/fd/{path[14:]}")
        require(link.startswith("/memfd:") and link.endswith(" (deleted)"), "host disk")
    cd = [d for d in disks if "media=cdrom" in d]
    devices = [d for d in options("-device") if d.startswith("ide-cd,")]
    require(len(cd) == len(devices) == int(present), "unexpected CD-ROM state")
    if present:
        require("readonly=on" in cd[0] and "id=disc" in cd[0]
                and "drive=disc" in devices[0] and "bootindex=1" in devices[0],
                "expected read-only bootable CD")
    require(options("-nic") == ["none"] and not any("usb-storage" in d for d in options("-device")),
            "unexpected network or USB installer")


def run(work, args):
    glyphs = font(work, args.font)
    password = secrets.token_hex(7)
    with ExitStack() as stack:
        disk = console.new_disk(stack)
        with ExitStack() as stick:
            cd, details = iso.read_image(args.directory, stick)
            with machine(work, args.firmware, medium=cd, preview_disk=disk,
                         optical=True, tcg=args.tcg) as (proc, monitor):
                c = Console(proc, monitor, glyphs, work)
                check_optical(proc, present=True)
                install(c, args, password)
        saved.clean(disk, details["esp"])
        expected = details["system_template"][console.APP]
        # Independent verifier and storage controller tests share a separate
        # test-only memfd type. Move bytes within tmpfs, never via a host file.
        test_disk = blank(stack)
        for pos in range(0, console.TARGET, saved.BLOCK):
            data = os.pread(disk, saved.BLOCK, pos)
            require(len(data) == saved.BLOCK, "short VM read")
            if data != saved.ZERO:
                require(os.pwrite(test_disk, data, pos) == saved.BLOCK, "short VM write")
        ident = verify(test_disk, expected)
        print("PASS booted via UEFI CD, ejected it, verified GPT, personalized EFI and ext4", flush=True)
        for step in (first, second, third):
            with guest(work, args, glyphs, test_disk) as c:
                check_optical(c.proc, present=False)
                login(c, args, password)
                step(c)
                c.line("off")
                shutdown(c)
            require(verify(test_disk, expected) == ident, "disk changed between boots")
            print(f"PASS {step.__name__} boot without CD, clean unmount", flush=True)
        print("PASS ISO installation, packages, services, saved home and persistent rollback")


if __name__ == "__main__":
    entry(__doc__, run)
