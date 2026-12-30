#!/usr/bin/env python3
"""Check uutils coreutils in the console and Foot on an installed workstation."""
from contextlib import ExitStack
import os
import re
import time

from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_desktop import click, panel, terminal, wait_frame
from workstation_uutils import COMMANDS, ORIGINAL_COMMANDS, TEXT_COMMANDS


def command_count(c):
    # The long manifest line would wrap on the VGA console.
    count = command(c, '(set -- $(cat /etc/nixith/coreutils); echo "$#")')
    old = str(len(ORIGINAL_COMMANDS) + 2)
    current = str(len(COMMANDS) + 2)
    require(count in (old, current), f"unexpected uutils manifest field count {count!r}")
    return int(count) - 2


def check_text_commands(c):
    for name in TEXT_COMMANDS:
        require(command(c, f"command -v {name}") == "/libexec/uutils/" + name,
                f"{name} is missing from the interactive PATH")
    command(c, "cd uutils-check")
    # QMP types only ASCII. BusyBox sh generates a UTF-8 name with a space.
    command(c, r"""f=$(printf '\321\202\320\265\321\201\321\202 x')""")
    command(c, r"""printf 'abc\n' >"$f"; ln -s "$f" uutils-link""")
    for expression, expected in (
        ("base64 uutils-link", "YWJjCg=="),
        ("comm -23 uutils-link /dev/null", "abc"),
        ("fold -w2 uutils-link", "ab\nc"),
        ("nl -w1 -s: uutils-link", "1:abc"),
        ("paste -d: uutils-link uutils-link", "abc:abc"),
        ("fold -w0 uutils-link >/dev/null 2>&1; echo $?", "1"),
        ('chmod 0 "$f"; paste -s uutils-link 2>/dev/null; echo $?', "1"),
        ('chmod 600 "$f"', ""),
        ("LC_ALL=C paste -s uutils-link >/dev/full; echo $?",
         "paste: No space left on device\n1"),
    ):
        require(command(c, expression) == expected, f"unexpected output for {expression!r}")
    command(c, "cd ..")
    print("PASS 5 text applets in console, path with Cyrillic and spaces, errors", flush=True)


def run(work, args):
    expected = os.environ.get("NIXITH_EXPECT_UUTILS")
    require(expected in (None, str(len(ORIGINAL_COMMANDS)), str(len(COMMANDS))),
            "NIXITH_EXPECT_UUTILS must be a supported command count")
    with ExitStack() as stack:
        vm = Workstation(work, args, stack)
        with vm.guest(network=True, restricted=True) as c:
            require(command(c, "uname -r") == "7.4.0", "wrong kernel")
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
            count = command_count(c)
            require(expected is None or str(count) == expected,
                    f"expected {expected} uutils commands, found {count}")
            expanded = count == len(COMMANDS)
            if expanded:
                check_text_commands(c)
            foot_applet = "fold" if expanded else "cat"
            c.line("desktop")
            wait_frame(c, "desktop", panel, timeout=65 if args.tcg else 18)
            click(c, 224)
            wait_frame(c, "uutils-foot", terminal, timeout=40 if args.tcg else 12)
            time.sleep(0.45)
            c.line(f"{foot_applet} --version >uutils-foot-version")
            time.sleep(0.35)
            c.monitor.key("f12")
            c.wait("Returned to the console.", timeout=35)
            require(f"{foot_applet} (uutils coreutils) 0.13.0"
                    == command(c, "cat uutils-foot-version"),
                    "Foot did not save the uutils version output to home")
            c.snapshot("uutils-console")
            print(f"PASS {count} uutils 0.13.0 commands in console, {foot_applet} in Foot, shared home, F12",
                  flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
