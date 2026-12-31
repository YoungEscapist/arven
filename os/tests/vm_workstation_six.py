#!/usr/bin/env python3
"""Exercise only the six requested uutils with BusyBox fallbacks on System r17."""
from contextlib import ExitStack

from vm_console_install import command, entry, require
from vm_workstation import Workstation, installed_prompt
from vm_workstation_personal import setup
from workstation_uutils_r17_edge import exercise


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        with machine.guest(desktop=True) as c:
            installed_prompt(c, args, first=True)

            def check(cmd, expected=""):
                output = command(c, cmd).removesuffix("demo@nixith-next").rstrip()
                if expected is not None:
                    require(output == expected, f"{cmd}: {output!r}, expected {expected!r}")
                return output

            check("busybox id -u", "1000")
            check("busybox uname -r", "7.4.0")
            check("busybox cat /proc/1/comm", "ninit")
            check("busybox ls -1 /libexec/uutils", "chgrp\nchown\ncoreutils\ndd\necho\nhostname\nprintf")
            for name in ("chgrp", "chown", "dd", "hostname"):
                check("command -v " + name, "/libexec/uutils/" + name)
            check("command -v cat", "/bin/cat")
            check("test ! -e /libexec/uutils/cat && echo fallback", "fallback")
            check("busybox env echo external", "external")
            check("busybox env printf %s external; echo", "external")
            health = check("nixith system doctor; echo $?", None)
            require(health.endswith("\n0") and health.count("[ok]") == 10 and
                    "uutils links  6\n" in health, "unexpected six-command diagnostics")
            c.snapshot("six")
            print("PASS six uutils links only, BusyBox fallback, 10 diagnostic checks", flush=True)
            exercise(check)
            require("generation 1 verified" in check("nit verify", None), "package contents changed")
            print("PASS UTF-8 and spaces, symlink, ownership, permissions and ENOSPC", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
