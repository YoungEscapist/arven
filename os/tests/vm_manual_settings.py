#!/usr/bin/env python3
"""Edit Rune in the live shell, install a custom account and verify its saved settings."""
from contextlib import ExitStack

import manual_guest
from vm_console_install import command, entry, require
from vm_workstation import Workstation


def setup(c, args, password, phrase):
    manual_guest.install(c, args, password, phrase, english=True, customize=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in (1, 2):
            with machine.guest(graphical_login=True) as c:
                if boot == 1:
                    c.wait("Type view, apply or Enter to keep a draft", timeout=140 if args.tcg else 60)
                    c.line("")
                    c.wait("Draft kept.")
                c.wait("anna@mintbox arven>", timeout=140 if args.tcg else 60)

                def check(cmd, wanted):
                    result = command(c, cmd).removesuffix("anna@mintbox").rstrip()
                    require(result == wanted, f"{cmd}: got {result!r}, expected {wanted!r}")

                check("busybox id -un", "anna")
                check("busybox hostname", "mintbox")
                check("echo $SHELL", "/bin/brush")
                if boot == 1:
                    check("arven system save --installed choices",
                          "Saved ~/choices/system.rune\nReview with arven system plan ~/choices/system.rune")
                check("p=choices/system.rune", "")
                check("grep -c mintbox $p", "1")
                check("grep -c 'language = en' $p", "1")
                check("arven system plan --installed $p",
                      "No changes to the installed configuration.\nPreview only. System and personal profile unchanged.")
            print(f"PASS custom account, hostname, language and exported Rune project on boot {boot}", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
