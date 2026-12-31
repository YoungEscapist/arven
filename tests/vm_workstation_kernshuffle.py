#!/usr/bin/env python3
"""Exercise two Linux 7.4 layouts on one LUKS2 VM, then recover the original EFI."""
import argparse
from contextlib import ExitStack, redirect_stderr
from io import StringIO
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess as sp
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from vm_console_install import Console, command as console_command, font, login, require, shutdown
from vm_diagnostic import qmp_process, vm
from vm_workstation import install, installed_prompt
from vm_workstation_saved import checksum
import console_iso as iso
import workstation
import workstation_kernel


def run(work, args):
    system = os.environ.get("NIXITH_SYSTEM_R13") == "1"

    def command(c, cmd):
        output = console_command(c, cmd)
        return output.removesuffix("demo@nixith-next").rstrip() if system else output

    with ExitStack() as stack:
        _, details = iso.read_image(args.directory, stack, iso.WORKSTATION, complete=True)
    ref = details["kernshuffle"]["kernel"][:16]
    rotating = args.rotate_kernel is not None
    name = "test-" + secrets.token_hex(7)
    if rotating:
        pending = args.rotate_kernel / (".next-" + name + "-" + details["esp"]["sha256"][:16])
        require(not os.path.lexists(pending), "test kernel path already exists")
        alt = None
    else:
        alt = workstation_kernel.match(details, args.next_kernel)["kernel"][:16]
    glyphs = font(work, args.font)
    password, phrase = secrets.token_hex(7), secrets.token_hex(11)
    following = None
    notes = []
    calls = []

    def drive(cmd, fds, check):
        require(not check and cmd[cmd.index("-display")+1].startswith("gtk"), "unexpected VM")
        cmd[cmd.index("-display")+1] = "none"
        phase = len(calls)
        calls.append(phase)
        if phase == 2:
            index = cmd.index("-netdev") + 1
            require(cmd[index] == "user,id=eth,ipv4=on,ipv6=off", "unexpected networking")
            cmd[index] += ",restrict=on"
        else:
            require(cmd[cmd.index("-nic")+1] == "none", "this boot must be offline")
        with qmp_process(work, cmd, fds) as (proc, monitor):
            c = Console(proc, monitor, glyphs, work)
            if phase == 0:
                install(c, args, password, phrase)
                return
            c.wait("Disk passphrase (Enter to power off)", timeout=160 if args.tcg else 50)
            c.line(phrase)
            if system:
                c.wait("Password:", timeout=160 if args.tcg else 50)
                c.line(password)
                installed_prompt(c, args, phase == 1)
                require(command(c, "id -u") == "1000", "unexpected System session UID")
                require(command(c, "command -v ptx") == "/libexec/uutils/ptx", "lost System utility profile")
                if os.environ.get("NIXITH_SYSTEM_R17") == "1":
                    require(command(c, "command -v dd") == "/libexec/uutils/dd", "lost System r17 command")
                    health = command(c, "nixith system doctor; echo $?")
                    require(health.endswith("\n0") and health.count("[ok]") == 10 and
                            "uutils links  90" in health, "wrong System r17 profile after rotation")
            else:
                login(c, args, password)
            expected = {2: alt, 3: following if rotating else ref}.get(phase, ref)
            require(command(c, "uname -r") == "7.4.0", "wrong kernel")
            require(command(c, "kernshuffle status") == "KernShuffle 7.4.0 " + expected, "wrong boot marker")
            require(command(c, "cat /proc/1/comm") == "ninit", "wrong init")
            require(command(c, "cat /sys/block/dm-0/dm/name") == "nx-state", "missing encrypted volume")
            note = command(c, "busybox sha256sum /sys/kernel/notes | busybox cut -c1-32")
            require(re.fullmatch("[0-9a-f]{32}", note), "missing kernel build notes")
            notes.append(note)
            if phase == 1:
                require(not command(c, "echo baseline >cold-note"), "write failed")
            elif phase == 2:
                require("10.0.2.15/24" in command(c, "net wait"), "missing test lease")
                require(command(c, "cat cold-note") == "baseline", "lost first generation")
                require(not command(c, "echo trial >cold-note"), "write failed")
            elif rotating and phase == 3:
                require(command(c, "cat cold-note") == "trial", "lost trial data")
                require(not command(c, "echo survived >cold-note"), "write during failed build")
            else:
                expected_data = "survived" if rotating else "trial"
                require(command(c, "cat cold-note") == expected_data, "lost data on fallback")
            require("generation 1 verified" in command(c, "nit verify"), "invalid package state")
            c.snapshot(f"boot-{phase}")
            c.line("off")
            shutdown(c)
            print(f"PASS boot {phase}: {expected}, kernel notes {note}, LUKS2 and ninit", flush=True)

    with tempfile.TemporaryDirectory(prefix="nx-shuffle-", dir="/dev/shm") as folder:
        build = Path(folder)
        fw = build / "uefi-user"
        fw.mkdir()
        for key in vm.FIRMWARE:
            shutil.copyfile(args.firmware / key, fw / key)
        snap = build / "workstation/console-vms" / name / "disk.nx"

        def launch(trial=False, check=False):
            rotate = args.rotate_kernel if rotating and (trial or not calls) else None
            return workstation.launch(build, name=name, check=check, tcg=args.tcg, network=trial and len(calls) == 2,
                                      kit=args.directory, next_kernel=args.next_kernel if trial else None,
                                      rotate_kernel=rotate)

        with patch.object(iso, "run_command", side_effect=drive):
            require(launch() == 0 and len(calls) == 2, "baseline first boot")
            if rotating:
                alt = workstation_kernel.match(details, pending)["kernel"][:16]
            saved = checksum(snap)
            require(launch(True, True) == 0 and len(calls) == 2 and checksum(snap) == saved,
                    "trial check changed the snapshot or booted")
            if rotating:
                require(workstation_kernel.match(details, pending)["kernel"][:16] == alt, "check consumed kernel")
            require(launch(True) == 0 and len(calls) == 3, "trial boot")
            if rotating:
                following = workstation_kernel.match(details, pending)["kernel"][:16]
                require(following not in (ref, alt), "did not prepare a distinct third kernel")
                print(f"PASS background rotation {ref} -> {alt} -> {following}", flush=True)
                # Only the background builder fails. The real guest must still unlock
                # and save its volume, leaving the last good layout available.
                def failed_build(argv, **kwargs):
                    require(argv[0] == "nice" and "relink" in argv, "unexpected builder")
                    return sp.Popen([sys.executable, "-I", "-c", "raise SystemExit(47)"], **kwargs)

                failure = SimpleNamespace(Popen=failed_build, DEVNULL=sp.DEVNULL)
                errors = StringIO()
                with patch.object(workstation_kernel, "sp", failure), redirect_stderr(errors):
                    require(launch(True) == 0 and len(calls) == 4, "failed builder prevented shutdown")
                require("не удалось перелинковать" in errors.getvalue(), "missing failure warning")
                require(workstation_kernel.match(details, pending)["kernel"][:16] == following,
                        "failed builder changed the pending kernel")
                print("PASS failed build preserved the pending kernel and clean shutdown", flush=True)
            count = 5 if rotating else 4
            require(launch() == 0 and len(calls) == count, "baseline fallback")
            require(launch(check=True) == 0 and len(calls) == count, "last snapshot invalid")
        require(notes[0] == notes[-1] and len(set(notes)) == len(notes) - 1,
                "the running kernel did not change and return")
        if rotating:
            require(workstation_kernel.match(details, pending)["kernel"][:16] == following,
                    "baseline consumed a pending kernel")
            shutil.rmtree(pending)
        print("PASS original EFI restored, user data persisted and kernel notes matched both baseline boots")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    kernel = parser.add_mutually_exclusive_group(required=True)
    kernel.add_argument("--next-kernel", type=Path)
    kernel.add_argument("--rotate-kernel", type=Path)
    parser.add_argument("--firmware", type=Path, default=Path("build/uefi-user"))
    parser.add_argument("--font", type=Path)
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--screens", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with ExitStack() as stack:
        if args.screens:
            args.screens.mkdir(mode=0o700)
            work = args.screens
        else:
            work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        run(work.resolve(), args)
