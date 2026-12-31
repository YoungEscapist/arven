#!/usr/bin/env python3
"""Prove the UEFI installer leaves ineligible and unconfirmed targets unchanged."""
from contextlib import ExitStack
import fcntl
import hashlib
import os
import re
import secrets
import installer_guest
import struct
import time

from console_guest import Console, font
from vm_console_install import BOUNDS, SIZE, entry, blank, efi, machine, require, shutdown


def digest(fd):
    with open(f"/proc/self/fd/{fd}", "rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def devices(disks):
    result = []
    for index, (case, fd) in enumerate(disks.items()):
        require(os.readlink(f"/proc/self/fd/{fd}") == "/memfd:nx-install-test (deleted)"
                and fcntl.fcntl(fd, fcntl.F_GET_SEALS) == BOUNDS, "anonymous guest disk required")
        readonly = ",readonly=on" if case == "readonly" else ""
        options = ",logical_block_size=4096,physical_block_size=4096" if case == "native4k" else ""
        result += ["-drive", f"if=none,id=d{index},format=raw,file=/proc/self/fd/{fd}{readonly}",
                   "-device", f"virtio-blk-pci,drive=d{index},serial=NX-{case}{options}"]
    return result, list(disks.values())


def tui_refusals(c):
    c.snapshot("refuse-select")
    rows = installer_guest.drives(c)
    choices = {serial.removeprefix("NX-"): name for name, _, serial in rows}
    require(len(rows) == 2 and set(choices) == {"dirty", "blank"},
            "ineligible disk visible or test disk missing")
    c.line("/dev/" + choices["blank"])
    c.wait("Select a listed disk")
    c.line(choices["dirty"])
    c.wait("Non-empty disk. No changes made.")
    password = secrets.token_hex(7)
    c.line(choices["blank"])
    c.wait("Login password")
    c.line(password)
    c.wait("Ready")
    c.line(password + "x")
    c.wait("Passwords do not match")
    installer_guest.credentials(c, password, name=choices["blank"])
    c.line("install " + choices["dirty"])
    c.wait("Confirmation did not match")
    c.line("")
    c.wait("Cancelled. No changes made.")
    c.snapshot("refused")
    installer_guest.power_off_from_disks(c)


def run(work, args):
    glyphs = font(work, args.font)
    with ExitStack() as stack:
        medium = efi.load(args.directory, stack, "install")
        disks = {name: blank(stack, SIZE-512 if name == "short" else SIZE)
                 for name in ("dirty", "short", "readonly", "partitioned", "native4k", "blank")}
        require(os.pwrite(disks["dirty"], b"\x01", SIZE - 1) == 1, "failed to seed dirty media")
        primary = bytes(4) + b"\x83" + bytes(3) + struct.pack("<II", 2048, 4096)
        require(os.pwrite(disks["partitioned"], primary + bytes(48) + b"\x55\xaa", 446) == 66,
                "failed to seed MBR")
        before = {name: digest(fd) for name, fd in disks.items()}
        with machine(work, args.firmware, medium=medium, target=devices(disks), tcg=args.tcg) as (proc, mon):
            c = Console(proc, mon, glyphs, work)
            if installer_guest.default_disk(c, args):
                tui_refusals(c)
            else:
                screen = c.wait("Disk name, rescan or off", timeout=140 if args.tcg else 40)
                c.snapshot("refuse-select")
                rows = re.findall(r"^  (vd[a-z]+)\s+\d+ MiB.*SN NX-([a-z0-9]+)$", screen, re.MULTILINE)
                choices = {case: name for name, case in rows}
                require(len(rows) == 2 and set(choices) == {"dirty", "blank"},
                        "ineligible disk visible or test disk missing")
                c.line("/dev/" + choices["blank"])
                c.wait("Select a disk by the exact name")
                c.line(choices["dirty"])
                c.wait("Non-empty disk. No changes made.")
                password = secrets.token_hex(7)
                c.line(choices["blank"])
                c.wait("New password:")
                c.line(password)
                c.wait("Confirm password:")
                c.line(password + "x")
                c.wait("Passwords do not match. No changes made.")
                c.line(choices["blank"])
                # Previous attempts remain visible. Synchronize on the latest prompts.
                wait_prompt(c, "New password:")
                c.line(password)
                wait_prompt(c, "Confirm password:")
                c.line(password)
                screen = c.wait("to write or Enter to cancel")
                require(password not in screen, "unexpected tty echo")
                c.line("install " + choices["dirty"])
                c.wait("Cancelled. No changes made.")
                c.snapshot("refused")
                c.line("off")
            shutdown(c)
        require(before == {name: digest(fd) for name, fd in disks.items()},
                "changed media after a refusal or cancellation")
        print("PASS all six disks byte-identical after dirty tail, short, read-only, partitioned, 4Kn,"
              " bad name, password mismatch and wrong confirmation")


def wait_prompt(c, text):
    until = time.monotonic() + 30
    while time.monotonic() < until:
        if c.text().endswith(text):
            return
        time.sleep(0.1)
    c.snapshot("timeout")
    raise TimeoutError("no prompt for " + text)


if __name__ == "__main__":
    entry(__doc__, run)
