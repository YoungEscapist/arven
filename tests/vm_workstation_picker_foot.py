#!/usr/bin/env python3
"""Check package editing in Foot on IWC and again in a Linux VT after leaving IWC."""
from contextlib import ExitStack
import time

import console_text
from installer_guest import keys
from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_desktop import click, panel, terminal, wait_frame
from vm_workstation_personal import setup
from vm_workstation_picker import BASE, PROMPT, finish, open_picker, states


def picker(frame):
    # The terminal is painted entirely inside the disposable guest.
    return (frame.pixels.count(bytes.fromhex("112630")) > 13000
            and frame.pixels.count(bytes.fromhex("193942")) > 5000
            and frame.pixels.count(bytes.fromhex("21636a")) > 2000)


def run(work, args):
    from vm_workstation_tools import SYSTEM_R13, SYSTEM_R17
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        with machine.guest(desktop=True) as c:
            c.wait("Type view, apply or Enter to keep a draft", timeout=130 if args.tcg else 60)
            c.line("")
            c.wait("Draft kept.")
            c.wait(PROMPT + " nixith>")

            def check(cmd, expected=""):
                text = command(c, cmd).removesuffix(PROMPT).rstrip()
                if expected is not None:
                    require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")
                return text

            c.line("desktop")
            wait_frame(c, "desktop", panel)
            click(c, 224)
            wait_frame(c, "foot", terminal)
            time.sleep(0.5)
            if SYSTEM_R13:
                # The terminal is a fresh PTY inside the disposable installation.
                c.line("for x in more ptx stty sync yes; do command -v $x; done >foot-path")
                c.line("stty -g >/dev/null && echo tty >foot-tty")
                c.line("printf 'zulu\\nalpha\\n' >foot-data")
                c.line("ptx foot-data | busybox awk '{print $1}' >foot-words")
                c.line("more foot-data && echo closed >foot-more")
                time.sleep(2.0 if args.tcg else 1.0)
                c.snapshot("foot-pager")
                keys(c, "q")
                time.sleep(0.75)
                c.line("timeout --foreground 2 yes ready | head -n 2 >foot-yes")
                c.line("sync -d foot-words && echo done >foot-status")
            if SYSTEM_R17:
                c.line("u=/libexec/uutils")
                c.line("for x in chgrp chown dd hostname; do command -v $x; done >foot-r17")
                c.line("hostname >foot-host")
                c.line("$u/echo NixithOS | dd bs=1 count=8 of=foot-copy status=none")
                c.line("chgrp demo foot-copy && chown 1000:1000 foot-copy && $u/printf ok >foot-owner")
            c.line("nixith packages && echo saved >foot-note")
            wait_frame(c, "foot-list", picker)
            keys(c, "tab m i c r o spc")
            wait_frame(c, "foot-choice", picker)
            keys(c, "ret")
            time.sleep(1.0 if args.tcg else 0.6)
            wait_frame(c, "foot-review", picker)
            keys(c, "f10")
            wait_frame(c, "foot-saved", terminal)
            c.line("exit")
            wait_frame(c, "closed", lambda f: panel(f) and not terminal(f))
            keys(c, "f12")
            c.wait("Returned to the console.")
            c.wait(PROMPT + " nixith>")
            check("cat foot-note", "saved")
            if SYSTEM_R13:
                check("cat foot-path", "\n".join("/libexec/uutils/" + name
                                                  for name in ("more", "ptx", "stty", "sync", "yes")))
                check("cat foot-tty foot-words foot-more foot-yes foot-status",
                      "tty\nalpha\nzulu\nclosed\nready\nready\ndone")
                print("PASS five System r13 commands in Foot with fresh PTY")
            if SYSTEM_R17:
                check("cat foot-r17", "\n".join("/libexec/uutils/" + name
                                                 for name in ("chgrp", "chown", "dd", "hostname")))
                check("cat foot-host", "nixith-next")
                check("cat foot-copy", "NixithOS")
                check("cat foot-owner", "ok")
                print("PASS all six System r17 applets in Foot on IWC")
            states(check, BASE, BASE | {"fd", "jq", "micro"})
            check("command -v micro || echo inactive", "inactive")
            require("+ micro" in check("nixith plan", None), "Foot draft not visible on the console")
            open_picker(c)
            aliases = {}
            console_text.load_installer_font(aliases=aliases)
            keys(c, "tab")
            c.wait("Личные пакеты".translate(str.maketrans(aliases)))
            c.snapshot("tty-again")
            keys(c, "tab")
            c.wait("Personal packages")
            finish(c)
            print("PASS Foot palette and package choice, alternate screen restored, draft visible on tty1 with RU glyphs")


if __name__ == "__main__":
    entry(__doc__, run)
