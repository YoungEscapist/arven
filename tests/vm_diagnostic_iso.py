#!/usr/bin/env python3
"""Check diskless UEFI CD diagnostics with both a USB and a PS/2 keyboard."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import re
import tempfile

from console_guest import Console, font
from vm_diagnostic import ROOT, qmp_process, vm
import console_iso as iso


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def exercise(work, args):
    glyphs = font(work, args.font)
    with ExitStack() as stack:
        cd, _ = iso.read_image(args.directory, stack, iso.DIAGNOSTIC)
        fw = {name: vm.copy_input(args.firmware / name, digest, stack) for name, digest in vm.FIRMWARE.items()}
        cmd, fds = iso.diagnostic_command(fw, cd, ps2=args.ps2, tcg=args.tcg)
        drives = [cmd[i + 1].split(",") for i, flag in enumerate(cmd) if flag == "-drive"]
        require(fds == (*fw.values(), cd) and len(drives) == 3, "unexpected disk or inherited descriptor")
        for drive, fd in zip(drives, fds, strict=True):
            require(f"file=/proc/self/fd/{fd}" in drive, "host path in drive")
        require(all("if=pflash" in drive for drive in drives[:2]), "unexpected firmware device")
        require({"media=cdrom", "readonly=on", "id=disc"} <= set(drives[2]), "expected read-only CD")
        require(cmd[cmd.index("-nic") + 1] == "none" and "-nodefaults" in cmd, "unexpected peripherals")
        require(cmd[cmd.index("-display") + 1] == "gtk,gl=off", "unexpected screen mode")
        cmd[cmd.index("-display") + 1] = "none"
        proc, monitor = stack.enter_context(qmp_process(work, cmd, fds))
        c = Console(proc, monitor, glyphs, work)
        overview = c.wait("Choose 1-4 or type off", timeout=140 if args.tcg else 40)
        c.snapshot("overview")
        for marker in ("Linux 7.4.0", "UEFI", "ninit as PID 1", "screen UID 1000",
                       "0 block devices", "no disk mounts", "0 external interfaces", "keyboard interfaces"):
            require(marker in overview, f"missing {marker!r} in hardware check")
        require(re.search(r"\b[1-9]\d* keyboard interfaces", overview), "no keyboard detected")
        print("PASS offline UEFI, Linux 7.4.0, ninit PID 1, screen UID 1000, no guest disks", flush=True)
        for key, title, name in (("2", "Address, vendor:device", "pci"),
                                 ("3", "Input modules and interfaces", "keyboard"),
                                 ("4", "Userspace processes", "processes"),
                                 ("1", "This session runs in RAM", "return")):
            c.line(key)
            screen = c.wait(title, timeout=15)
            c.snapshot(name)
            if key == "4":
                require(re.search(r"PID 1\s+ninit\s+parent 0", screen), "unexpected PID 1")
        c.line("install vda")
        c.wait("Use a page number", timeout=10)
        c.line("off")
        require(proc.wait(timeout=30) == 0, "poweroff failed")
        print("PASS", "PS/2" if args.ps2 else "USB", "navigation, rejected installer input and clean shutdown")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--ps2", action="store_true")
    parser.add_argument("--tcg", action="store_true")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with ExitStack() as stack:
        if args.screens is None:
            dest = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        else:
            dest = args.screens
            dest.mkdir(mode=0o700)
        exercise(dest.resolve(), args)
