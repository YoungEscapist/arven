#!/usr/bin/env python3
"""Check Brush, personal rc, isolated Nith shells, safe login and a saved profile."""
from contextlib import ExitStack

from vm_console_account import menu
from vm_console_install import command, entry, require
from vm_workstation import Workstation, installed_prompt
from vm_workstation_personal import setup

PROMPT = "demo@nixith-next"


def output(c, cmd):
    return command(c, cmd).removesuffix(PROMPT).rstrip()


def expect(c, cmd, expected=""):
    text = output(c, cmd)
    require(text == expected, f"{cmd} returned {text!r}, expected {expected!r}")


def identity(c, *, safe):
    path = "/bin/sh" if safe else "/bin/brush"
    expect(c, "busybox id -u", "1000")
    expect(c, "uname -mr", "7.4.0 x86_64")
    expect(c, "cat /proc/1/comm", "ninit")
    expect(c, 'echo "$SHELL"', path)
    expect(c, "busybox readlink /proc/$$/exe", "/bin/busybox" if safe else path)
    expect(c, "busybox awk -F: '$3==1000{print $7}' /etc/passwd", path)
    expect(c, "busybox awk -F: '$3==0{print $7}' /etc/passwd", "/bin/sh")
    expect(c, "busybox readlink /bin/sh", "busybox")
    expect(c, "cat /etc/shells", "/bin/sh\n/bin/brush")
    if safe:
        expect(c, "test ! -d /run/brush && echo isolated", "isolated")
        expect(c, 'echo "$BRUSH_VERSION$FROM_RC"')
        expect(c, "test ! -f loaded && echo clean", "clean")
        return
    expect(c, "echo $BRUSH_VERSION", "0.5.0")
    expect(c, "echo $HISTFILE", "/run/brush/console.history")
    expect(c, "busybox stat -c '%u %a' /run/brush", "1000 700")
    expect(c, "command -v cat", "/libexec/uutils/cat")
    expect(c, "type -t commands nixith off reboot", "function\nfunction\nfunction\nfunction")


def preview(c):
    expect(c, "p=/etc/nixith/system/next.nith")
    expect(c, "s='nixith system shell'")
    expect(c, "echo 'echo $SHELL $BRUSH_VERSION' | $s $p", "/bin/brush 0.5.0")
    expect(c, "echo 'exit 37' | $s $p; echo $?", "37")
    expect(c, "echo 'echo $FROM_RC' | $s $p")
    expect(c, "test ! -f loaded && echo isolated", "isolated")
    c.line("clear")
    c.line("nixith system shell $p")
    screen = c.wait("tools>")
    require("Temporary shell" in screen and "90 uutils commands" in screen, "unexpected tool set")
    c.line("echo $SHELL $BRUSH_VERSION")
    c.wait("tools> echo $SHELL $BRUSH_VERSION\n/bin/brush 0.5.0\ntools>")
    c.line("readlink /proc/$$/exe")
    c.wait("tools> readlink /proc/$$/exe\n/bin/brush\ntools>")
    c.line("readlink $(command -v cat)")
    c.wait("tools> readlink $(command -v cat)\n/libexec/uutils/cat\ntools>")
    c.snapshot("brush-preview")
    c.line("exit")
    c.wait("tools> exit\nexit\n" + PROMPT + " nixith>")
    expect(c, "test ! -f loaded && echo isolated", "isolated")
    expect(c, "command -v cat", "/libexec/uutils/cat")
    print("PASS piped and interactive Brush previews, status 37, no user rc, original PATH", flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        with machine.guest(desktop=True, exit_shell=True) as c:
            installed_prompt(c, args, first=True)
            c.line("clear")
            identity(c, safe=False)
            expect(c, "a=(NixithOS Brush); echo ${a[1]} ${a[0]}", "Brush NixithOS")
            expect(c, "commands | busybox grep -c 'nit list.*nit verify'", "1")
            expect(c, "nixith system source", "/etc/nixith/system/next.nith")
            c.snapshot("brush-console")
            expect(c, "echo 'export FROM_RC=yes; echo ok >>loaded' >.brushrc")
            expect(c, "echo marker >/run/brush/previous")
            preview(c)
            require("Package generation 2" in output(c, "nixith apply"), "apply failed")
            require("generation 2 verified" in output(c, "nit verify"), "cannot verify packages")
        print("PASS login on tty1, array syntax, commands, apply, exit closed LUKS2", flush=True)

        def login_safe(c):
            menu(c, "safe")
            c.line(machine.password)

        with machine.guest(login_test=login_safe) as c:
            c.wait("Temporary profile.", timeout=150 if args.tcg else 65)
            c.wait(PROMPT + " nixith>")
            identity(c, safe=True)
            c.snapshot("brush-safe")
            require("generation 1 verified" in output(c, "nit verify"), "wrong temporary profile")
        print("PASS safe login used BusyBox, skipped ~/.brushrc and the saved packages", flush=True)
        with machine.guest() as c:
            installed_prompt(c, args, first=False)
            identity(c, safe=False)
            expect(c, "echo $FROM_RC", "yes")
            expect(c, "cat loaded", "ok")
            expect(c, "test ! -e /run/brush/previous && echo clean", "clean")
            require("generation 2 verified" in output(c, "nit verify"), "saved packages not restored")
            require("Package generation 1" in output(c, "nixith rollback"), "rollback failed")
            require("generation 1 verified" in output(c, "nit verify"), "wrong rollback generation")
            expect(c, "cat loaded", "ok")
            c.snapshot("brush-restored")
        print("PASS cold boot, private per-boot history, rc once, rollback and poweroff", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
