#!/usr/bin/env python3
"""Exercise an abrupt stop, stale sockets, mismatched data and cloned disk IDs."""
from contextlib import ExitStack
import json
import os
import secrets

from console_guest import Console, font
from console_installed import DATA_OFFSET, verify
from vm_console_install import (SIZE, blank, command, efi, entry, guest, install, login,
                                machine, require, shutdown, target)


def run(work, args):
    glyphs = font(work, args.font)
    password = secrets.token_hex(7)
    with ExitStack() as stack:
        disk = blank(stack)
        with ExitStack() as stick:
            medium = efi.load(args.directory, stick, "install")
            with guest(work, args, glyphs, disk, medium) as c:
                install(c, args, password)
        expected = json.loads((args.directory / "manifest.json").read_bytes())["details"]["system_template"][efi.APP]
        identity = verify(disk, expected)
        with guest(work, args, glyphs, disk) as c:
            login(c, args, password)
            require(command(c, "test -r /state/password || echo private") == "private", "account file visible")
            require("Package generation 2" in command(c, "nixith apply demo"), "profile activation")
            require(not command(c, "echo synced >note && busybox sync"), "could not sync note")
            # This specific disposable VM owns the test target. Do not send
            # any guest shutdown command or give ninit a chance to clean up.
            c.proc.kill()
            require(c.proc.wait(timeout=15) < 0, "guest did not stop abruptly")
        require(verify(disk, expected, clean=False) == identity, "disk changed on crash")
        try:
            verify(disk, expected)
        except AssertionError as error:
            require("dirty" in str(error), "expected an ext4 journal recovery")
        else:
            raise AssertionError("power-cut test did not leave an active filesystem")
        with guest(work, args, glyphs, disk) as c:
            login(c, args, password)
            require(command(c, "cat note") == "synced", "lost synced note")
            require(command(c, "cat report.log") == "42\n42", "lost saved service after power cut")
            require("Package generation 2" in command(c, "nixith status"), "lost generation after power cut")
            require(command(c, "nixith recover") == "no pending change", "unexpected pending journal")
            require("generation 2 verified" in command(c, "nit verify"), "broken personal package store")
            c.snapshot("recovered")
            c.line("off")
            shutdown(c)
        require(verify(disk, expected) == identity, "recovery did not clean ext4")
        print("PASS abrupt stop, journal replay, private state, synced home and active profile", flush=True)

        # Only the GPT regions are duplicated. The clone has no data
        # filesystem. Boot must reject the ambiguity before mounting either.
        clone = blank(stack)
        for offset, length in ((0, 34 * 512), (SIZE - 33 * 512, 33 * 512)):
            require(os.pwrite(clone, os.pread(disk, length, offset), offset) == length, "short GPT copy")
        argv, fds = target(disk, "virtio")
        argv += ["-drive", f"if=none,id=clone,format=raw,file=/proc/self/fd/{clone}",
                 "-device", "virtio-blk-pci,drive=clone,serial=NX-duplicate"]
        with machine(work, args.firmware, target=(argv, [*fds, clone])) as (proc, mon):
            c = Console(proc, mon, glyphs, work)
            screen = c.wait("multiple copies of this system disk detected")
            require("Password:" not in screen, "ambiguous disk reached login")
            c.snapshot("duplicate")
            shutdown(c)
        require(verify(disk, expected) == identity, "ambiguous disk modified")
        print("PASS duplicate GPT identity refused before login", flush=True)

        marker = DATA_OFFSET + 1024 + 104
        initial = os.pread(disk, 1, marker)
        require(os.pwrite(disk, bytes([initial[0] ^ 1]), marker) == 1, "failed to alter test UUID")
        with guest(work, args, glyphs, disk) as c:
            screen = c.wait("unexpected data filesystem")
            require("Password:" not in screen, "wrong partition reached login")
            c.snapshot("wrong-id")
            shutdown(c)
        require(os.pwrite(disk, initial, marker) == 1, "failed to restore test UUID")
        require(verify(disk, expected) == identity, "partition mismatch was not isolated")
        print("PASS wrong data filesystem identity refused before mount", flush=True)


if __name__ == "__main__":
    entry(__doc__, run, allow_tcg=False)
