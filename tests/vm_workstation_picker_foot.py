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
