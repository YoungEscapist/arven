#!/usr/bin/env python3
"""Diagnose a temporary profile and the next normal boot of Workstation System r16."""
from contextlib import ExitStack
import os
import re

from vm_console_account import menu
from vm_console_install import command, entry, require
from vm_workstation import Workstation, installed_prompt
from vm_workstation_personal import setup


ACCOUNT = "demo"
HOST = "nixith-next"
RUNTIME = "/run/user/1000"
RECOVERY = "[!!] Recovery boot. Checking temporary generations only"


def shell(c, cmd):
    return command(c, cmd).removesuffix(f"{ACCOUNT}@{HOST}").rstrip()


def selected(c, root):
    require(not shell(c, f"r={root}"), "cannot select profile directory for inspection")
    packages = shell(c, 'busybox readlink "$r/nit/profile"')
    services = shell(c, 'busybox readlink "$r/ninit-demo/current"')
    nit = re.fullmatch(r"profiles/([1-9][0-9]*)", packages)
    ninit = re.fullmatch(r"generations/([1-9][0-9]*)", services)
    require(nit and ninit, "invalid package or service selection")
    return int(nit[1]), int(ninit[1])


def doctor(c, pair, *, temporary=False):
    c.line("clear")
    lines = shell(c, "nixith system doctor; echo $?").splitlines()
    require(lines and lines.pop() == ("1" if temporary else "0"), "wrong doctor exit status")
    require(all(word not in "\n".join(lines) for word in (ACCOUNT, HOST, "fd", "jq", "/saved-profile")),
            "doctor exposed account, host, or saved profile details")
    require("[ok] Linux 7.4.0" in lines, "wrong kernel")
    packages, services = pair
    require(f"[ok] Journal matches selections  nit {packages}  ninit {services}" in lines,
            "doctor reported a different selection")
    require([line for line in lines if line.startswith("[!!]")] == ([RECOVERY] if temporary else []),
            "unexpected diagnostic warnings")
    if temporary:
        lines.remove(RECOVERY)
        require(lines.pop() == "nixith: review lines marked [!!]", "unexpected doctor failure")
    if os.environ.get("NIXITH_SYSTEM_R18") == "1":
        selection = "utilities=busybox  shell=sh" if temporary else "utilities=uutils  shell=brush"
        matches = [row for row in lines if row.endswith(selection)]
        require(len(matches) == 1, "wrong login shell or command set in doctor")
        lines[lines.index(matches[0])] = matches[0].removesuffix(selection)
    return lines


def tools(c, *, safe):
    if os.environ.get("NIXITH_SYSTEM_R17") != "1":
        return
    names = ("chgrp", "chown", "dd", "hostname")
    if safe:
        require("/libexec/uutils" not in shell(c, "echo $PATH"), "recovery inherited uutils")
        require(shell(c, "busybox id -u") == "1000", "unexpected recovery UID")
        require(shell(c, "busybox echo recovery | busybox dd bs=1 count=8 2>/dev/null; echo")
                == "recovery", "BusyBox recovery pipeline failed")
        require(shell(c, "echo true | nixith system shell /etc/nixith/system/next.nith 2>/dev/null; echo $?")
                == "1", "recovery accepted the regular profile")
    else:
        for name in names:
            require(shell(c, "command -v " + name) == "/libexec/uutils/" + name, "lost " + name)
    print("PASS", "BusyBox temporary profile" if safe else "returned to uutils", flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)

        with machine.guest(desktop=True) as c:
            installed_prompt(c, args, first=True)
            initial = selected(c, RUNTIME)
            require(initial == (1, 1), "unexpected first profile")
            baseline = doctor(c, initial)
            require("Package generation 2" in shell(c, "nixith apply"), "cannot apply the draft")
            saved = selected(c, RUNTIME)
            require(saved[0] == 2, "applied package generation was not selected")
            require("generation 2 verified" in shell(c, "nit verify"), "invalid applied packages")
            applied = doctor(c, saved)

        def login_safe(c):
            menu(c, "safe")
            c.line(machine.password)

        with machine.guest(login_test=login_safe) as c:
            screen = c.wait(f"{ACCOUNT}@{HOST} nixith>", timeout=125 if args.tcg else 60)
            require("Temporary profile." in screen, "safe login did not start a temporary profile")
            require(selected(c, RUNTIME) == initial, "safe login selected the saved generations")
            require(selected(c, "/saved-profile") == saved, "saved generations were lost")
            require("generation 1 verified" in shell(c, "nit verify"), "invalid temporary packages")
            require(doctor(c, initial, temporary=True) == baseline,
                    "safe doctor changed the report beyond the temporary-profile warning")
            c.snapshot("safe")
            tools(c, safe=True)
            print("PASS safe login preserved the applied profile and doctor reported temporary generations", flush=True)

        with machine.guest() as c:
            installed_prompt(c, args, first=False)
            require(selected(c, RUNTIME) == saved, "normal login did not restore the applied selections")
            require("generation 2 verified" in shell(c, "nit verify"), "invalid restored packages")
            require(doctor(c, saved) == applied, "normal doctor did not confirm the restored selections")
            c.snapshot("recovered")
            tools(c, safe=False)
            print("PASS normal cold boot restored the applied generations and doctor returned 0", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
