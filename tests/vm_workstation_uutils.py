#!/usr/bin/env python3
"""Check uutils coreutils in the console and Foot on an installed workstation."""
from contextlib import ExitStack
import re
import time

from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_desktop import click, panel, terminal, wait_frame


def run(work, args):
    with ExitStack() as stack:
        vm = Workstation(work, args, stack)
        with vm.guest(network=True, restricted=True) as c:
            require(command(c, "id -u") == "1000", "wrong demo uid")
            require(command(c, "cat /proc/1/comm") == "ninit", "wrong PID 1")
            require("0.13.0" in command(c, "cat --version"),
                    "cat is not uutils 0.13.0")
            for cmd in ("mkdir uutils-check", "echo b 2 >uutils-in",
                        "echo a 1 >>uutils-in", "echo a 1 >>uutils-in",
                        "cp uutils-in uutils-copy"):
                command(c, cmd)
            require(command(c, "cut -d ' ' -f1 uutils-copy | sort | uniq")
                    == "a\nb", "uutils pipeline failed")
            require(command(c, "wc -l uutils-copy") == "3 uutils-copy",
                    "uutils wc failed")
            require(re.fullmatch(r"[0-9a-f]{64}  uutils-copy",
                                 command(c, "sha256sum uutils-copy")) is not None,
                    "uutils sha256sum failed")
            require(command(c, "mv uutils-copy uutils-moved && cat uutils-moved")
                    == "b 2\na 1\na 1", "uutils mv failed")
            c.line("desktop")
            wait_frame(c, "desktop", panel, timeout=65 if args.tcg else 18)
            click(c, 224)
            wait_frame(c, "uutils-foot", terminal, timeout=40 if args.tcg else 12)
            time.sleep(0.45)
            c.line("cat --version >uutils-foot-version")
            time.sleep(0.35)
            c.monitor.key("f12")
            c.wait("Returned to the console.", timeout=35)
            require("0.13.0" in command(c, "cat uutils-foot-version"),
                    "Foot did not save the uutils version output to home")
            c.snapshot("uutils-console")
            print("PASS uutils 0.13.0 in console and Foot, coreutils operations, shared home, F12", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
