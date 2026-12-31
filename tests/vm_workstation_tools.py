#!/usr/bin/env python3
"""Verify editable projects, personal recovery and the additional uutils in an installed guest."""
from contextlib import ExitStack

from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_project import setup


NOTICE = "Preview only. System and personal profile unchanged."
VANILLA = "No changes to the image configuration.\n" + NOTICE
INSTALLED = "~ language  ru -> en\n" + NOTICE


def saved(label):
    return f"Saved ~/{label}/next.nith\nReview with nixith system plan ~/{label}/next.nith"


def inspect(c, check, prompt, boot):
    check("nixith system source", "/etc/nixith/system/next.nith")
    report = command(c, "nixith system").removesuffix(prompt).rstrip()
    for row in ("language ru en", "uutils 64 commands in image, enabled", "Access doas-rs simulator (3 rules)"):
        require(row in " ".join(report.split()), f"missing {row} in report: {report!r}")
    if boot == 1:
        c.snapshot("settings")
        check("busybox cp profile.nith before")
        check("HOME=/tmp nixith system save base", saved("base"))
        check("nixith system save --installed mine", saved("mine"))
    check("nixith system plan base/next.nith", VANILLA)
    check("nixith system plan mine/next.nith", INSTALLED)
    if boot == 1:
        c.snapshot("saved")
    check("p=/etc/nixith/system")
    check("busybox cmp $p/next.nith base/next.nith && echo ok", "ok")
    for item in ("workstation.nith", "etc/passwd", "etc/group"):
        check(f"busybox cmp $p/{item} mine/{item} && echo ok", "ok")
    check("stat -c %a mine mine/etc mine/next.nith mine/etc/passwd", "700\n700\n600\n600")
    if boot == 1:
        check("nixith system save mine 2>/dev/null || echo exists", "exists")
        check("busybox ln -s missing trap")
        check("nixith system save trap 2>/dev/null || echo kept", "kept")
        check("readlink trap", "missing")
        check("nixith system save ../outside 2>/dev/null || echo blocked", "blocked")
        check("test ! -e /tmp/base && echo ok", "ok")
        check("r=/run/user/1000/nit")
        check("busybox chmod 000 $r")
        try:
            check("nixith status 2>/dev/null || echo unavailable", "unavailable")
            check("nixith system source", "/etc/nixith/system/next.nith")
            check("nixith system save rescue", saved("rescue"))
            check("nixith system plan rescue/next.nith", VANILLA)
        finally:
            check("busybox chmod 700 $r")
        c.snapshot("recovery")
    check("busybox cmp before profile.nith && echo same", "same")
    check("doas-rs check", "valid simulation: doas-rs (3 rules)")
    require("generation 1 verified" in command(c, "nit verify"), "personal package generation changed")
    print(f"PASS boot {boot}, verified base and installed choices, account templates, personal profile and simulation")


def files(c, check, boot):
    if boot == 1:
        for name in ("install", "link", "mkfifo", "truncate", "unlink"):
            check(f"command -v {name}", f"/libexec/uutils/{name}")
        check("install -D -m 0600 mine/next.nith copies/file")
        check("link copies/file copies/hard")
        check("mkfifo -m 0600 copies/pipe")
        check("test -p copies/pipe && echo fifo", "fifo")
        check("truncate -s 64 copies/hard")
        check("stat -c %s copies/file", "64")
        check("unlink copies/hard")
        check("unlink copies/pipe")
        c.snapshot("files")
    check("stat -c %a:%s:%h copies/file", "600:64:1")
    check("test ! -e copies/hard && test ! -e copies/pipe && echo clean", "clean")
    print(f"PASS boot {boot}, uutils install, hard links, FIFO, truncate and unlink")


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in (1, 2):
            with machine.guest(desktop=True) as c:
                prompt = "demo@nixith-next"
                c.wait(prompt + " nixith>", timeout=90 if args.tcg else 35)

                def check(cmd, expected=""):
                    text = command(c, cmd).removesuffix(prompt).rstrip()
                    require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")

                check("uname -r", "7.4.0")
                check("cat /proc/1/comm", "ninit")
                check("id -u", "1000")
                inspect(c, check, prompt, boot)
                files(c, check, boot)


if __name__ == "__main__":
    entry(__doc__, run)
