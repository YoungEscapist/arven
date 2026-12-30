#!/usr/bin/env python3
"""Boot the ISO as USB storage, install to a non-aligned SATA disk, and move it between controllers."""
from contextlib import ExitStack
import os
import re
import secrets
import installer_guest

from vm_console_install import (Console, blank, command, entry, font, install, login, machine,
                                require, shutdown, target, verify)
from vm_console_refuse import devices, digest
import console_iso as iso
import console_runtime as console


# A size beyond the fixed preview, with 63 extra logical sectors after a MiB boundary.
SIZE = (2 << 30) + 63 * 512


def drives(system, spare, bus):
    # This is deliberately the first disk on the PCI bus and remains writable.
    # Check every byte after the guest stops, including the successful install.
    extra, pins = devices({"spare": spare})
    main, fds = target(system, bus)
    return extra + main, pins + fds


def run(work, args):
    glyphs = font(work, args.font)
    password = secrets.token_hex(7)
    with ExitStack() as stack:
        disk = blank(stack, SIZE)
        spare = blank(stack)
        marker = secrets.token_bytes(128)
        for offset in (0, (200 << 20) + 517, console.TARGET - len(marker)):
            require(os.pwrite(spare, marker, offset) == len(marker), "failed to seed other disk")
        previous = digest(spare)
        with ExitStack() as stick:
            medium, details = iso.read_image(args.directory, stick)
            with machine(work, args.firmware, medium=medium, target=drives(disk, spare, "sata"),
                         tcg=args.tcg) as (proc, mon):
                c = Console(proc, mon, glyphs, work)
                tui = installer_guest.default_disk(c, args)
                choices = installer_guest.drives(c) if tui else re.findall(
                    r"^  (\S+)\s+(\d+) MiB.*SN (\S+)$", c.text(), re.MULTILINE)
                names = [name for name, size, serial in choices if name.startswith("sd")
                         and size == "2048" and serial == "NX-test-1"]
                require(len(choices) == 2 and len(names) == 1 and ("vda", "512", "NX-spare") in choices,
                        f"expected just a SATA disk and a spare, got {choices!r}")
                install(c, args, password, name=names[0], tui=tui)
        expected = details["system_template"][console.APP]
        identity = verify(disk, expected)
        require(digest(spare) == previous, "installation touched a different disk")
        print(f"PASS USB boot from hybrid ISO, selected {names[0]}, verified both GPT copies and other disk", flush=True)

        for bus, name in (("nvme", "nvme0n1"), ("virtio", "vdb")):
            with machine(work, args.firmware, target=drives(disk, spare, bus), tcg=args.tcg) as (proc, mon):
                c = Console(proc, mon, glyphs, work)
                screen = c.wait("Password:", timeout=120 if args.tcg else 40)
                require(re.search(r"ninit\s+/\s+" + name + r"\s*$", screen, re.MULTILINE),
                        f"did not boot from {name}")
                login(c, args, password)
                if bus == "nvme":
                    require(not command(c, "echo original >controller"), "cannot write to home on NVMe")
                    require("Package generation 2" in command(c, "nixith apply demo"), "profile activation")
                    require(command(c, "cat report.log") == "42", "missing report on NVMe")
                else:
                    require(command(c, "cat controller") == "original", "home lost on controller change")
                    require(command(c, "cat report.log") == "42\n42", "service state lost on controller change")
                    require("generation 2 verified" in command(c, "nit verify"), "profile verification")
                c.snapshot("controller-" + bus)
                c.line("off")
                shutdown(c)
            require(verify(disk, expected) == identity, "installation identity changed")
            require(digest(spare) == previous, "other disk changed on boot")
            print(f"PASS {name} with unchanged installation ID, clean ext4 and byte-identical spare", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
