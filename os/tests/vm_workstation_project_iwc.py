#!/usr/bin/env python3
"""The alternate Workstation project starts IWC even without a graphical launch hint."""
from contextlib import ExitStack
import time

from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_desktop import click, panel, terminal, wait_frame


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack)
        with machine.guest(graphical_login=True) as c:
            wait_frame(c, "automatic", panel, timeout=100 if args.tcg else 25)
            click(c, 224)
            wait_frame(c, "foot", terminal, timeout=60 if args.tcg else 15)
            time.sleep(0.7)
            c.line("command -v sha512sum >proof")
            time.sleep(0.65)
            c.monitor.key("f12")
            c.wait("Returned to the console.", timeout=45)
            c.wait("nixith>")

            def check(cmd, wanted):
                actual = command(c, cmd)
                require(actual == wanted, f"{cmd}: {actual!r}, expected {wanted!r}")

            check("cat proof", "/libexec/uutils/sha512sum")
            report = command(c, "nixith system")
            c.snapshot("defaults")
            for row in ("desktop iwc iwc", "language en en", "locale en_US.UTF-8 en_US.UTF-8",
                        "timezone UTC UTC", "keyboard us,ru us,ru", "network dhcp dhcp",
                        "uutils 3 commands in image, enabled", "Access disabled"):
                require(row in " ".join(report.split()), f"missing {row} in report: {report!r}")
            check("cat /run/nixith-settings/desktop", "iwc")
            check("cat /etc/nixith/coreutils", "uutils 0.13.0\ncat od sha512sum")
            check("busybox ls -1 /libexec/uutils | busybox sort", "cat\ncoreutils\nod\nsha512sum")
            check("command -v doas-rs || echo absent", "absent")
            check("test ! -e /etc/nixith/access.plan && echo disabled", "disabled")
            check("nith access /etc/nixith/system/next.nith | busybox tr '\\t' ' '", "nith-access-1 none 0")
            check("nith uutils /etc/nixith/system/next.nith >p && echo ok", "ok")
            check("busybox cmp p /etc/nixith/uutils.plan && echo same", "same")
            check("cat /proc/1/comm", "ninit")
            check("uname -r", "7.4.0")
            check("id -u", "1000")
            c.snapshot("commands")
            print("PASS automatic IWC without --desktop, Foot, three selected links, no access simulator")


if __name__ == "__main__":
    entry(__doc__, run)
