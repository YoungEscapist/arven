#!/usr/bin/env python3
"""Exercise the actual workstation launcher and its clean shutdown signal.

All files and QMP sockets are private to the test. The launcher sees a copy
of the ISO and the same anonymous disk types as an ordinary GTK session.
"""
from pathlib import Path
import hashlib
import os
import secrets
import shutil
import stat
import tempfile
from unittest.mock import patch

from vm_console_account import menu
from vm_console_install import Console, command as console_command, entry, font, login, require, shutdown
from vm_diagnostic import qmp_process, vm
from vm_workstation import install, installed_prompt
import console_iso as iso
import workstation


def checksum(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def run(work, args):
    iso.verify_kit(args.directory, iso.WORKSTATION)
    glyphs = font(work, args.font)
    password, phrase = secrets.token_hex(7), secrets.token_hex(10)
    calls = []
    brush = os.environ.get("NIXITH_SYSTEM_R18") == "1"

    def command(c, line):
        text = console_command(c, line)
        return text.removesuffix("demo@nixith-next").rstrip() if brush else text


    def drive(cmd, fds, check):
        if check:
            raise AssertionError("check must not start a VM")
        require(cmd[cmd.index("-display") + 1] == "gtk,gl=off,zoom-to-fit=on", "unexpected display type")
        cmd[cmd.index("-display") + 1] = "none"
        require(cmd[cmd.index("-nic") + 1] == "none", "this test must remain offline")
        phase = len(calls)
        calls.append(phase)
        with qmp_process(work, cmd, fds) as (proc, monitor):
            c = Console(proc, monitor, glyphs, work)
            if phase == 0:
                install(c, args, password, phrase)
                return
            c.wait("Disk passphrase (Enter to power off)", timeout=160 if args.tcg else 50)
            if phase == 3:
                c.line("")
                shutdown(c)
                return
            c.line(phrase)
            if phase == 4:
                c.wait("Password:", timeout=160 if args.tcg else 45)
                menu(c, "safe")
                c.line(password)
                require("Temporary profile." in c.wait("nixith>"), "safe login not available")
                require("Start desktop from" in command(c, "desktop"), "safe profile allowed a desktop")
                require("ninit-demo" in command(c, "ls /saved-profile"), "saved profile is missing")
                if os.environ.get("NIXITH_EXPECT_R3") == "1":
                    require("/libexec/uutils" not in command(c, "echo $PATH"), "safe PATH used uutils")
                    require("generation 1 verified" in command(c, "nit verify"), "unsafe temporary profile")
                    require(command(c, "busybox sha256sum -c /etc/nixith/nit.sha256") == "/bin/nit: OK",
                            "offline client differs in recovery")
                    require(command(c, "id -u") == "1000", "safe login must stay unprivileged")
                    require(command(c, "command -v sudo || echo absent") == "absent", "sudo in recovery")
                    print("PASS temporary profile, BusyBox recovery PATH and same offline nit", flush=True)
            elif brush and phase == 1:
                c.wait("Password:", timeout=160 if args.tcg else 55)
                c.line(password)
                installed_prompt(c, args, first=True)
            else:
                login(c, args, password)
            if brush:
                expected = "/bin/busybox" if phase == 4 else "/bin/brush"
                require(command(c, "busybox readlink /proc/$$/exe") == expected, "wrong saved login shell")
            if phase == 1:
                require(not command(c, "echo original >saved-note"), "write failed")
                require("Package generation 2" in command(c, "nixith apply demo"), "activation failed")
                require(command(c, "cat report.log") == "42", "user service did not run")
                c.snapshot("saved")
            elif phase == 2:
                require(command(c, "cat saved-note") == "original", "file not saved")
                require(command(c, "cat report.log") == "42\n42", "profile not restored")
                require(not command(c, "echo partial >saved-note"), "write failed")
                command(c, "busybox sync")
                c.snapshot("aborted")
                # Equivalent to closing the GTK window before typing off.
                monitor._execute("quit")
                shutdown(c)
                return
            elif phase == 4:
                require(command(c, "cat saved-note") == "original", "unclean session replaced the last save")
                require(command(c, "cat report.log") == "42", "aborted service changes persisted")
                c.snapshot("safe")
            elif phase == 5:
                require(command(c, "cat saved-note") == "original", "saved file did not survive recovery")
                require(command(c, "cat report.log") == "42\n42", "saved profile failed after safe login")
                require("Package generation 1" in command(c, "nixith rollback"), "rollback failed")
                require("generation 1 verified" in command(c, "nit verify"), "wrong restored profile")
                c.line("clear")
                c.wait("nixith>")
                c.line("reboot")
                c.wait("LUKS2 data closed.", timeout=40)
                c.wait("Disk passphrase (Enter to power off)", timeout=160 if args.tcg else 60)
                c.line(phrase)
                login(c, args, password)
                require("generation 1 verified" in command(c, "nit verify"), "reboot lost rollback")
                if brush:
                    require(command(c, "echo $SHELL $BRUSH_VERSION") == "/bin/brush 0.5.0",
                            "reboot did not restart Brush")
                if os.environ.get("NIXITH_EXPECT_R3") == "1":
                    require(command(c, "command -v arch") == "/libexec/uutils/arch", "normal PATH not restored")
                    require('deny root ["/bin/sh"]' in command(c, "doas-rs list-self"),
                            "the system policy changed on reboot")
                if os.environ.get("NIXITH_EXPECT_R4") == "1":
                    require(command(c, "command -v numfmt") == "/libexec/uutils/numfmt", "missing numfmt")
                    require(command(c, "doas-rs diff-self /etc/nixith/access.plan") ==
                            "simulation: diff-self uid=1000 (no execution)", "policy comparison failed")
                if os.environ.get("NIXITH_EXPECT_R5") == "1":
                    require(command(c, "command -v sha512sum") == "/libexec/uutils/sha512sum",
                            "file commands not restored")
                    require(command(c, "nith uutils /etc/nixith/uutils.nith >saved.plan") == "",
                            "failed to compile the command profile")
                    require(command(c, "busybox cmp saved.plan /etc/nixith/uutils.plan && echo same") == "same",
                            "command profile changed after restore")
                    print("PASS restored uutils command profile and SHA-512 after reboot", flush=True)
                c.snapshot("reboot")
            else:
                raise AssertionError("unscheduled VM launch")
            c.line("off")
            c.wait("LUKS2 data closed.", timeout=40)
            shutdown(c)

    with tempfile.TemporaryDirectory(prefix="nx-encrypted-", dir="/dev/shm") as folder:
        build = Path(folder)
        shutil.copytree(args.directory, build / "workstation-7.4", copy_function=shutil.copyfile)
        firmware = build / "uefi-user"
        firmware.mkdir()
        for key in vm.FIRMWARE:
            shutil.copyfile(args.firmware / key, firmware / key)
        snap = build / "workstation/console-vms/closed/disk.nx"

        def launch(check=False):
            return workstation.launch(build, name="closed", check=check, tcg=args.tcg, network=False)

        with patch.object(iso, "run_command", side_effect=drive):
            require(launch() == 0 and len(calls) == 2, "initial install and boot")
            require(stat.S_IMODE(snap.stat().st_mode) == 0o600 and snap.stat().st_uid == os.getuid(),
                    "snapshot permissions")
            first = checksum(snap)
            require(launch(check=True) == 0 and len(calls) == 2, "check started QEMU")
            for phase in (2, 3):
                try:
                    launch()
                except ValueError as exc:
                    require("did not confirm" in str(exc), f"unexpected save failure: {exc}")
                else:
                    raise AssertionError("saved an interrupted session")
                require(len(calls) == phase + 1 and checksum(snap) == first, "last save changed")
            print("PASS last good snapshot survived abort after sync and cancel at disk prompt", flush=True)
            require(launch() == 0 and len(calls) == 5, "safe login session")
            require(launch() == 0 and len(calls) == 6, "reboot session")
            require(launch(check=True) == 0, "could not load final snapshot")
            print("PASS encrypted snapshots, safe login, rollback, in-guest reboot and re-unlock", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
