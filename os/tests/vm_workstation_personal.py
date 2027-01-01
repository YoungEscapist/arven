#!/usr/bin/env python3
"""Verify the first-login Nith preset independently of the active package generation."""
import os
from contextlib import ExitStack

from installer_guest import credentials, keys, start
from vm_console_install import command, entry, require, shutdown
from vm_workstation import Workstation
from vm_workstation_tools import NOTICE, UUTILS_COUNT, saved


def setup(c, args, password, phrase):
    if os.environ.get("ARVEN_MANUAL") == "1":
        import manual_guest
        return manual_guest.install(c, args, password, phrase)
    require(start(c, args), "Next TUI expected")
    c.snapshot("welcome-en")
    keys(c, "ret")
    c.wait("Language and time")
    keys(c, "f10")
    system = c.wait("System preferences")
    require("arven" in system and "Console" in system, "missing system defaults")
    keys(c, "f10")
    page = " ".join(c.wait("Software and Rune profile").split())
    require(all(row in page for row in ("jq [+]", "fd [+]", "tree [ ]")), "wrong choices")
    c.snapshot("preset")
    keys(c, "f10")
    c.wait("Choose a disk")
    c.wait("/dev/vda")
    c.line("vda")
    plan = credentials(c, password, phrase)
    require("Profile hello, ripgrep, jq, fd" in " ".join(plan.split()) and ", tree" not in plan,
            "first-login plan changed on confirmation")
    c.snapshot("confirm")
    c.line("install vda")
    c.wait("Installation complete", timeout=350 if args.tcg else 110)
    shutdown(c)
    print("PASS installer had fd and jq selected before input, unchanged on review", flush=True)


def preview(selection, delta):
    return ("First-login extras  " + selection + "\n"
            + (delta or "No changes to the current package selection.") + "\n" + NOTICE)


def inspect(c, boot, check):
    check("uname -r", "7.4.0")
    check("cat /proc/1/comm", "ninit")
    check("id -u", "1000")
    check("stat -c '%u %g %a' /run/nixith-settings/personal", "0 1000 440")
    check("cat /run/nixith-settings/personal", "fd,jq")
    check("p=/etc/arven/system.rune")
    check("m=mine/next.nith")
    check("pkg='nixith system packages'")
    summary = " ".join(check("nixith system", None).split())
    count = max(74, UUTILS_COUNT)
    require("personal fd,jq fd,jq" in summary and f"uutils {count} commands in image, enabled" in summary,
            "wrong preset or shell in system report")
    if boot == 1:
        check("busybox cp profile.nith before")
        check("nixith system save --installed mine", saved("mine"))
        check("busybox grep -F 'personal = [fd, jq]' $m | busybox wc -l", "1")
        check("nixith system diff $p $m", "~ language  ru -> en\n" + NOTICE)
    check("nixith system plan --installed $m", "No changes to the installed configuration.\n" + NOTICE)
    check("busybox cmp before profile.nith && echo same", "same")
    check("doas-rs check", "valid simulation: doas-rs (3 rules)")
    if boot == 1:
        check("command -v jq || echo absent", "absent")
        check("$pkg $p", preview("fd,jq", "+ fd\n+ jq"))
        check("t=mine/try.nith")
        for selection in ("none", "fd", "jq", "tree", "fd,tree", "jq,tree", "fd,jq,tree"):
            value = "" if selection == "none" else selection
            check(f"busybox sed 's/fd, jq/{value}/' $m >$t")
            check("$pkg $t", preview(selection, "\n".join("+ " + n for n in value.split(",") if n)))
        c.snapshot("proposals")
        for expr in ("s/fd, jq/fd, fd/", "s/fd, jq/admin/", "/personal =/d"):
            check(f"busybox sed '{expr}' $m >$t")
            check("$pkg $t 2>/dev/null || echo blocked", "blocked")
        check("busybox cmp before profile.nith && echo same", "same")
        require("generation 1 verified" in check("nit verify", None), "preview changed personal packages")
        check("busybox sed 's/fd, jq/tree/' $m >$t")
        check("nixith system diff $m $t", "~ personal  fd,jq -> tree\n" + NOTICE)
        check("busybox sed 's/fd, jq//' $m >mine/base.nith")
        check("nixith system diff $m mine/base.nith", "~ personal  fd,jq -> none\n" + NOTICE)
        print("PASS all eight signed catalog selections previewed, invalid or omitted lists refused", flush=True)
        require("Package generation 2" in check("nixith apply", None), "draft did not activate explicitly")
    require("generation 2 verified" in check("nit verify", None), "explicit activation did not persist")
    check("echo 42 | jq .", "42")
    require("fd " in check("fd --version", None), "fd missing")
    check("command -v tree || echo absent", "absent")
    check("$pkg $m", preview("fd,jq", ""))
    check("$pkg mine/try.nith", preview("tree", "- fd\n- jq\n+ tree"))
    check("$pkg mine/base.nith", preview("none", "- fd\n- jq"))
    check("busybox cmp before profile.nith && echo same", "same")
    c.snapshot("active" if boot == 1 else "after-reboot")
    if boot == 2:
        require("Package generation 1" in check("nixith rollback", None), "cannot undo the package choice")
        check("command -v jq || echo absent", "absent")
        require("generation 1 verified" in check("nit verify", None), "wrong rollback")
        check("nixith system save --installed again", saved("again"))
        check("busybox cmp $m again/next.nith && echo same", "same")
        check("$pkg again/next.nith", preview("fd,jq", "+ fd\n+ jq"))
        check("busybox cmp before profile.nith && echo same", "same")
        c.snapshot("rollback")
    print(f"PASS boot {boot}, verified preset and independent personal package state", flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in (1, 2):
            with machine.guest(desktop=True) as c:
                prompt = "demo@arven"
                if boot == 1:
                    message = c.wait("Type view, apply or Enter to keep a draft", timeout=120 if args.tcg else 60)
                    require("+ fd\n+ jq" in message and "+ tree" not in message, "unexpected first login plan")
                    c.snapshot("first-login")
                    c.line("")
                    c.wait("Draft kept.")
                screen = c.wait(prompt + " arven>", timeout=120 if args.tcg else 50)
                require(("First login" in screen) == (boot == 1), "review repeated or skipped")

                def check(cmd, expected=""):
                    text = command(c, cmd).removesuffix(prompt).rstrip()
                    if expected is not None:
                        require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")
                    return text

                inspect(c, boot, check)


if __name__ == "__main__":
    entry(__doc__, run)
