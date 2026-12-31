#!/usr/bin/env python3
"""Carry installed shell or personal package preferences into a second UEFI installation, offline."""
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
    page = " ".join(c.wait("Software and Nith profile").split())
    if args.personal:
        if args.rebuilt:
            require("ISO profile Off" in page and "[+]" not in page, "[] did not override the ISO template")
            if args.choose_template:
                keys(c, "spc")
                c.wait("On")
                page = " ".join(c.text().split())
                require("ISO profile On" in page and "[+]" not in page, "could not re-enable ISO template")
        else:
            require("fd [+]" in page and "jq [+]" in page and "tree [ ]" in page, "wrong initial preset")
            keys(c, "spc down spc")
            page = c.wait("Find files by name")
            require("[+]" not in page, "package selection was not cleared")
        c.snapshot("template" if args.choose_template else "empty")
    keys(c, "f10")
    c.wait("/dev/vda")
    c.line("vda")
    plan = credentials(c, password, phrase)
    require("Console / DHCPv4 / BusyBox" in " ".join(plan.split()), "shell selection was lost on review")
    if args.choose_template:
        require("Profile Nith from ISO" in " ".join(plan.split()), "template not confirmed")
    elif args.personal:
        require("Profile hello, ripgrep" in " ".join(plan.split()) and "ripgrep," not in plan
                and "Nith from ISO" not in plan, "unexpected profile on review")
    c.snapshot("review")
    c.line("install vda")
    c.wait("Installation complete", timeout=350 if args.tcg else 110)
    shutdown(c)


def reference(args):
    # This is a fixed fixture, never an arbitrary user project. Verify all four
    # files against independent host expectations before handing any to a build.
    filename = "next-personal.nith" if args.personal else "next-utilities.nith" if args.subset else "next-shell.nith"
    project = workstation_system.compile_project(
        ROOT / "configs/console" / filename,
        ROOT / "build/nith-host", args.ninit, args.engine)
    allowed = {"next.nith", "workstation.nith", "etc/passwd", "etc/group"}
    require(project.sources.keys() == allowed, "unexpected packaged files")
    sources = project.sources.copy()
    for before, after in ((b"language = ru", b"language = en"), (b"utilities = uutils", b"utilities = busybox")):
        require(sources["next.nith"].count(before) == 1, "unexpected setup template")
        sources["next.nith"] = sources["next.nith"].replace(before, after)
    if args.personal:
        original = b"personal = [fd, jq]"
        require(sources["next.nith"].count(original) == 1, "unexpected personal package preset")
        sources["next.nith"] = sources["next.nith"].replace(original, b"personal = []")
    return sources


def visit(path, args, expected):
    path.mkdir(mode=0o700)
    with ExitStack() as stack:
        machine = Workstation(path, args, stack, setup=install)
        with machine.guest(desktop=True) as c:
            prompt = "demo@nixith-next"
            screen = c.wait(prompt + " nixith>", timeout=90 if args.tcg else 35)
            if args.personal:
                require("First login" not in screen, "unexpected first-profile activation prompt")

            def get(cmd):
                return command(c, cmd).removesuffix(prompt).rstrip()

            require(get("uname -r") == "7.4.0" and get("cat /proc/1/comm") == "ninit", "wrong guest")
            require(get("id -u") == "1000", "wrong session")
            row = "utilities busybox busybox" if args.rebuilt else "utilities uutils busybox"
            summary = " ".join(get("nixith system").split())
            count = (3 if args.rebuilt else 74) if args.subset else 74 if args.personal else 69
            require(row in summary and f"uutils {count} commands in image, BusyBox selected" in summary,
                    "mismatch between image and installed defaults")
            require("/libexec/uutils" not in get("echo $PATH"), "unexpected uutils in shell path")
            require(get("busybox test -x /libexec/uutils/dir && echo present") == "present", "missing applet")
            require(get("doas-rs check") == "valid simulation: doas-rs (3 rules)", "policy changed")
            require(get("nixith system save --installed transfer") == saved("transfer"), "cannot save setup")
            delta = "~ language  ru -> en\n~ utilities  uutils -> busybox\n" + NOTICE
            if args.personal:
                from vm_workstation_personal import preview
                delta = delta.replace(NOTICE, "~ personal  fd,jq -> none\n" + NOTICE)
                row = "personal none none" if args.rebuilt else "personal fd,jq none"
                require(row in summary, "unexpected personal selection after installation")
                require(get("nixith system packages transfer/next.nith") == preview("none", ""),
                        "empty selection changed the base packages")
                require(get("busybox cmp profile.nith /etc/nixith/user/profile.nith && echo ok") == "ok",
                        "a first-login draft replaced the base profile")
                if args.rebuilt:
                    require(get("busybox test -s /etc/nixith/first-profile.nith && echo present") == "present",
                            "separate ISO template missing from fixture")
                print("PASS explicit [] kept the base profile without activation", flush=True)
            require(get("nixith system plan transfer/next.nith") == (VANILLA if args.rebuilt else delta),
                    "saved project differs from the selected preferences")
            c.snapshot("verify")
            if args.subset or args.personal:
                require(get("nixith system plan --installed transfer/next.nith")
                        == "No changes to the installed configuration.\n" + NOTICE, "incorrect installed plan")
                if args.subset and args.rebuilt:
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


def visit_template(path, args):
    """The ISO profile is a separate proposal, never a package-list export."""
    args = copy(args)
    args.choose_template = True
    path.mkdir(mode=0o700)
    with ExitStack() as stack:
        machine = Workstation(path, args, stack, setup=install)
        with machine.guest(desktop=True) as c:
            review = c.wait("Type view, apply or Enter to keep a draft", timeout=120 if args.tcg else 60)
            require("+ jq" in review and "+ fd" not in review and "+ tree" not in review, "wrong ISO profile")
            c.line("")
            c.wait("Draft kept.")
            prompt = "demo@nixith-next"
            c.wait(prompt + " nixith>", timeout=90 if args.tcg else 35)

            def get(cmd):
                return command(c, cmd).removesuffix(prompt).rstrip()

            require(get("uname -r") == "7.4.0" and get("cat /proc/1/comm") == "ninit", "wrong guest")
            require(get("busybox cmp profile.nith /etc/nixith/first-profile.nith && echo ok") == "ok",
                    "unexpected first-profile contents")
            require("personal none iso" in " ".join(get("nixith system").split()), "missing override")
            require("separate ISO profile" in get("nixith system save --installed copy"),
                    "an arbitrary ISO profile cannot be reduced to the extras list")
            require(get("busybox test ! -e copy && echo clean") == "clean", "partial project saved")
            require(get("nixith system save base") == saved("base"), "base image export failed")
            require(get("nixith system plan --installed base/next.nith") ==
                    "~ personal  iso -> none\n" + NOTICE, "misreported ISO override")
            require("generation 1 verified" in get("nit verify"), "template was activated without consent")
            c.snapshot("override")
    print("PASS manually selected ISO draft remained private and inactive, base project still exportable", flush=True)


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
    # With a separate ISO template present, [] must still suppress its first-login draft.
    template = ["--first-profile", ROOT / "configs/user/report.nith"] if args.personal else []
    sp.run([sys.executable, "-B", ROOT / "tools/make_workstation.py", again.directory, *template,
            "--system-profile", folder / "next.nith", "--ninit", args.ninit,
            "--profile", args.profile, "--kernshuffle", args.kernshuffle,
            "--access-engine", args.engine, "--access-nit", args.nit], check=True, cwd=ROOT, timeout=600)
    second = visit(work / "second", again, expected)
    require(expected == second, "second export did not match the project used for rebuilding")
    print("PASS fresh UEFI install defaults to English and BusyBox with identical second export", flush=True)
    if args.personal:
        visit_template(work / "template", again)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    for name in ("ninit", "profile", "kernshuffle", "engine", "nit"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--tcg", action="store_true")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--subset", action="store_true", help="rebuild System r6 with three chosen applets")
    choice.add_argument("--personal", action="store_true", help="rebuild System r7 with an explicit empty preset")
    parser.set_defaults(bus="virtio", ps2=False, choose_template=False)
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
