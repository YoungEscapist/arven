#!/usr/bin/env python3
"""Carry an installed shell preference into a second UEFI installation, offline."""
import argparse
import base64
from contextlib import ExitStack
from copy import copy
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

from installer_guest import credentials, keys, start
from vm_console_install import command, require, shutdown
from vm_diagnostic import ROOT
from vm_workstation import Workstation
from vm_workstation_tools import NOTICE, VANILLA, saved
import workstation_system


def install(c, args, password, phrase):
    require(start(c, args, english=not args.rebuilt), "Workstation wizard expected")
    c.wait("Start installation")
    keys(c, "ret")
    c.wait("Language and time")
    keys(c, "f10")
    system = c.wait("System preferences")
    expected = "BusyBox" if args.rebuilt else "uutils"
    require("Shell utilities " + expected in " ".join(system.split()), "incorrect default shell utilities")
    c.snapshot("default")
    if not args.rebuilt:
        keys(c, "down down down down down right")
        c.wait("BusyBox")
    keys(c, "f10")
    c.wait("Software and Nith profile")
    keys(c, "f10")
    c.wait("/dev/vda")
    c.line("vda")
    plan = credentials(c, password, phrase)
    require("Console / DHCPv4 / BusyBox" in " ".join(plan.split()), "shell selection was lost on review")
    c.snapshot("review")
    c.line("install vda")
    c.wait("Installation complete", timeout=350 if args.tcg else 110)
    shutdown(c)


def reference(args):
    # This is a fixed fixture, never an arbitrary user project. Verify all four
    # files against independent host expectations before handing any to a build.
    project = workstation_system.compile_project(
        ROOT / "configs/console" / ("next-utilities.nith" if args.subset else "next-shell.nith"),
        ROOT / "build/nith-host", args.ninit, args.engine)
    allowed = {"next.nith", "workstation.nith", "etc/passwd", "etc/group"}
    require(project.sources.keys() == allowed, "unexpected packaged files")
    sources = project.sources.copy()
    for before, after in ((b"language = ru", b"language = en"), (b"utilities = uutils", b"utilities = busybox")):
        require(sources["next.nith"].count(before) == 1, "unexpected setup template")
        sources["next.nith"] = sources["next.nith"].replace(before, after)
    return sources


def visit(path, args, expected):
    path.mkdir(mode=0o700)
    with ExitStack() as stack:
        machine = Workstation(path, args, stack, setup=install)
        with machine.guest(desktop=True) as c:
            prompt = "demo@nixith-next"
            c.wait(prompt + " nixith>", timeout=90 if args.tcg else 35)

            def get(cmd):
                return command(c, cmd).removesuffix(prompt).rstrip()

            require(get("uname -r") == "7.4.0" and get("cat /proc/1/comm") == "ninit", "wrong guest")
            require(get("id -u") == "1000", "wrong session")
            row = "utilities busybox busybox" if args.rebuilt else "utilities uutils busybox"
            summary = " ".join(get("nixith system").split())
            count = (3 if args.rebuilt else 74) if args.subset else 69
            require(row in summary and f"uutils {count} commands in image, BusyBox selected" in summary,
                    "mismatch between image and installed defaults")
            require("/libexec/uutils" not in get("echo $PATH"), "unexpected uutils in shell path")
            require(get("busybox test -x /libexec/uutils/dir && echo present") == "present", "missing applet")
            require(get("doas-rs check") == "valid simulation: doas-rs (3 rules)", "policy changed")
            require(get("nixith system save --installed transfer") == saved("transfer"), "cannot save setup")
            delta = "~ language  ru -> en\n~ utilities  uutils -> busybox\n" + NOTICE
            require(get("nixith system plan transfer/next.nith") == (VANILLA if args.rebuilt else delta),
                    "saved project differs from the selected preferences")
            c.snapshot("verify")
            if args.subset:
                require(get("nixith system plan --installed transfer/next.nith")
                        == "No changes to the installed configuration.\n" + NOTICE, "incorrect installed plan")
                if args.rebuilt:
                    require(get("busybox test ! -e /libexec/uutils/ls && echo absent") == "absent",
                            "unselected applet was still installed")
                    require(get("busybox sed 's/utilities = busybox/utilities = uutils/' "
                                "transfer/next.nith >transfer/try.nith") == "", "cannot edit utility choice")
                    require(get("s='nixith system shell transfer/try.nith'") == "", "variable")
                    # readlink isn't one of the three selected commands.
                    require(get("echo 'busybox readlink $(command -v expr)' | $s") == "/libexec/uutils/expr",
                            "the selected uutils subset was not applied")
                    require(get("busybox sed 's/cat, dir, expr/cat, dir, expr, ls/' "
                                "transfer/try.nith >transfer/extra.nith") == "", "cannot edit subset")
                    require(get("echo id | nixith system shell transfer/extra.nith 2>/dev/null || echo blocked")
                            == "blocked", "accepted an absent uutils applet")
                    require(get("command -v dir || echo original") == "original", "parent PATH changed")
                    c.snapshot("subset")
            # No shared directory, network or access to the encrypted disk.
            # Read small public sources through the test guest's VGA console.
            received = {}
            for name, wanted in expected.items():
                lines = get("busybox base64 -w 96 transfer/" + name).splitlines()
                require(0 < len(lines) <= 32 and all(0 < len(line) <= 96 for line in lines), "bad frame")
                raw = base64.b64decode("".join(lines), validate=True)
                require(raw == wanted, f"unexpected public project file {name}")
                received[name] = raw
    return received


def run(work, args):
    expected = reference(args)
    first = copy(args)
    first.rebuilt = False
    received = visit(work / "first", first, expected)
    folder = work / "transferred"
    workstation_system.write_project(folder, received)
    print("PASS captured and verified the four installed Nith project files over VGA", flush=True)
    if args.subset:
        # Keep the byte-identical exported original alongside the edited project.
        import workstation_uutils
        old = b"    uutils = [" + ", ".join(workstation_uutils.REVIEWED).encode() + b"]"
        new = b"    uutils = [cat, dir, expr]"
        require(received["next.nith"].count(old) == 1, "unexpected public profile")
        expected = dict(received)
        expected["next.nith"] = received["next.nith"].replace(old, new)
        folder = work / "subset-project"
        workstation_system.write_project(folder, expected)
    again = copy(args)
    again.rebuilt = True
    again.directory = work / "second-iso"
    sp.run([sys.executable, "-B", ROOT / "tools/make_workstation.py", again.directory,
            "--system-profile", folder / "next.nith", "--ninit", args.ninit,
            "--profile", args.profile, "--kernshuffle", args.kernshuffle,
            "--access-engine", args.engine, "--access-nit", args.nit], check=True, cwd=ROOT, timeout=600)
    second = visit(work / "second", again, expected)
    require(expected == second, "second export did not match the project used for rebuilding")
    print("PASS fresh UEFI install defaults to English and BusyBox with identical second export", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    for name in ("ninit", "profile", "kernshuffle", "engine", "nit"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--subset", action="store_true", help="rebuild System r6 with three chosen applets")
    parser.set_defaults(bus="virtio", ps2=False)
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o077)
    for key, value in vars(options).items():
        if isinstance(value, Path):
            setattr(options, key, value.absolute())
    if options.screens is None:
        with tempfile.TemporaryDirectory(prefix="shell-rebuild-", dir=ROOT / "build") as tmp:
            run(Path(tmp), options)
    else:
        options.screens.mkdir(mode=0o700)
        run(options.screens, options)
