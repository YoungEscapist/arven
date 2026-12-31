#!/usr/bin/env python3
"""Check uutils coreutils in the console and Foot on an installed workstation."""
from contextlib import ExitStack
import os
import re
import time

from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_desktop import click, panel, terminal, wait_frame
from workstation_uutils import (ADDITIONAL_TEXT_COMMANDS, COMMANDS, EXPANDED_COMMANDS, EXTRA_COMMANDS,
                                FILE_COMMANDS, ORIGINAL_COMMANDS, SESSION_COMMANDS, TEXT_COMMANDS,
                                WITH_FILES)


ORIGINAL_COUNT = len(ORIGINAL_COMMANDS)
TEXT_COUNT = ORIGINAL_COUNT + len(TEXT_COMMANDS)
ADDITIONAL_TEXT_COUNT = TEXT_COUNT + len(ADDITIONAL_TEXT_COMMANDS)
SUPPORTED_COUNTS = (ORIGINAL_COUNT, TEXT_COUNT, ADDITIONAL_TEXT_COUNT, len(COMMANDS),
                    len(EXPANDED_COMMANDS), len(WITH_FILES))


def command_count(c):
    # The long manifest line would wrap on the VGA console.
    count = command(c, '(set -- $(cat /etc/nixith/coreutils); echo "$#")')
    require(count in {str(size + 2) for size in SUPPORTED_COUNTS},
            f"unexpected uutils manifest field count {count!r}")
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


def check_additional_text_commands(c):
    for name in ADDITIONAL_TEXT_COMMANDS:
        require(command(c, f"command -v {name}") == "/libexec/uutils/" + name,
                f"{name} is missing from the interactive PATH")
    command(c, "cd uutils-check")
    # Keep using the symlink to the file whose name contains Cyrillic and a space.
    command(c, r"""printf 'a\t1\nb\t2\n' >uutils-link""")
    command(c, r"""printf 'a red\nb blue\n' >labels""")
    command(c, r"""printf 'b c\na b\n' >edges""")
    for expression, expected in (
        ("expand -t4 uutils-link", "a   1\nb   2"),
        ("expand -t4 uutils-link | unexpand -a -t4 | base64", "YQkxCmIJMgo="),
        ("join uutils-link labels", "a 1 red\nb 2 blue"),
        ("tac uutils-link | expand -t4", "b   2\na   1"),
        ("tsort edges", "a\nb\nc"),
        ("expand -t0 uutils-link >/dev/null 2>&1; echo $?", "1"),
        ("unexpand -t0 uutils-link >/dev/null 2>&1; echo $?", "1"),
        ("join uutils-link missing >/dev/null 2>&1; echo $?", "1"),
        (r"printf 'a b\nb a\n' | tsort >/dev/null 2>&1; echo $?", "1"),
        ('chmod 0 "$f"; tac uutils-link 2>/dev/null; echo $?', "1"),
        ('chmod 600 "$f"', ""),
    ):
        require(command(c, expression) == expected, f"unexpected output for {expression!r}")
    for expression in ("expand uutils-link", "join uutils-link labels", "tac uutils-link",
                       "tsort edges", "unexpand uutils-link"):
        require(command(c, f"{expression} >/dev/full 2>&1; echo $?") == "1",
                f"{expression!r} did not report a /dev/full write failure")
    command(c, "cd ..")
    print("PASS expand, join, tac, tsort, unexpand in console, errors and /dev/full", flush=True)


def check_session_commands(c):
    for name in SESSION_COMMANDS:
        # BusyBox sh resolves pwd to its builtin before searching PATH.
        if name != "pwd":
            require(command(c, f"command -v {name}") == "/libexec/uutils/" + name,
                    f"{name} is missing from the interactive PATH")
    for expression, expected in (
        ("arch", "x86_64"),
        ("NX_SAMPLE=ok printenv NX_SAMPLE", "ok"),
        ("/libexec/uutils/pwd -P", "/home/demo"),
        ("arch extra >/dev/null 2>&1; echo $?", "1"),
        ("groups nxmissing 2>/dev/null; echo $?", "1"),
        ("printenv NX_MISSING_SAMPLE; echo $?", "1"),
        ("/libexec/uutils/pwd -Z >/dev/null 2>&1; echo $?", "1"),
        ("tty </dev/null; echo $?", "not a tty\n1"),
    ):
        require(command(c, expression) == expected, f"unexpected output for {expression!r}")
    require(command(c, "groups").split() == command(c, "id -Gn").split(),
            "groups disagrees with id")
    require(re.fullmatch(r"/dev/(tty[0-9]+|console)", command(c, "tty")), "expected a virtual console")
    print("PASS arch, groups, printenv, external pwd, tty in console and errors", flush=True)


def check_tee_failover(c):
    require("tee" in ORIGINAL_COMMANDS, "tee is missing from the pinned workstation applet set")
    require(command(c, "command -v tee") == "/libexec/uutils/tee", "tee is missing from the interactive PATH")
    # Keep VGA input shorter than one line. Multiple buffers and a nonzero
    # tail let cmp distinguish a truncated copy from an earlier result.
    work = "/run/user/1000/uutils-tee"
    require(not command(c, f"mkdir {work} && cd {work}"), "cannot enter scratch directory")
    require(command(c, "pwd") == work, "wrong scratch directory")
    require(not command(c, "busybox dd if=/dev/zero of=in bs=1024 count=257 2>/dev/null"), "dd failed")
    for n, destinations in enumerate(("good /dev/full", "/dev/full good"), 1):
        command(c, f"echo tail-{n} >>in")
        require(command(c, "wc -c <in").strip() == str(257 * 1024 + 7 * n), "wrong input size")
        status = command(c, f"tee {destinations} <in >out 2>err; echo $?")
        require(status == "1", f"tee returned {status!r} with destinations {destinations!r}")
        for path in ("out", "good"):
            require(command(c, f"busybox cmp -s in {path}; echo $?") == "0",
                    f"tee lost bytes in {path} with destinations {destinations!r}")
        error = command(c, "cat err")
        require("/dev/full" in error and "No space left on device" in error,
                f"tee did not report ENOSPC for /dev/full with destinations {destinations!r}")
    require(not command(c, "cd /home/demo"), "cannot leave scratch directory")
    print("PASS tee preserves stdout and a writable destination when /dev/full fails", flush=True)


def check_extra_commands(c):
    for name in EXTRA_COMMANDS:
        require(command(c, f"command -v {name}") == "/libexec/uutils/" + name,
                f"{name} is missing from the interactive PATH")
    for expression, expected in (
        ("echo foo | base32", "MZXW6CQ="),
        ("echo foo | base32 | base32 -d", "foo"),
        ("echo foo | basenc --base16", "666F6F0A"),
        ("cksum /dev/null", "4294967295 0 /dev/null"),
        ("echo one two three | fmt -w 7", "one two\nthree"),
        ("numfmt --to=iec 1024", "1.0K"),
        ("numfmt --from=iec 1K", "1024"),
        ("echo bad | base32 -d >/dev/null 2>&1; echo $?", "1"),
        ("numfmt --to=iec 1024 >/dev/full 2>&1; echo $?", "1"),
    ):
        require(command(c, expression) == expected, f"unexpected output for {expression!r}")
    c.snapshot("extra-commands")
    print("PASS base32, basenc, cksum, fmt, numfmt in the installed shell", flush=True)


def check_file_commands(c):
    for name in FILE_COMMANDS:
        require(command(c, f"command -v {name}") == "/libexec/uutils/" + name,
                f"{name} is missing from the interactive PATH")
    require(command(c, "nith uutils /etc/nixith/uutils.nith >seen.plan && echo ok") == "ok",
            "cannot compile the installed command selection")
    require(command(c, "busybox cmp -s seen.plan /etc/nixith/uutils.plan; echo $?") == "0",
            "Nith uutils selection differs from the installed plan")
    require(not command(c, "cd uutils-check"), "cannot enter uutils-check")
    command(c, "printf 'abcdefg\\n' >abc")
    command(c, "split -b3 abc part.")
    command(c, "busybox cat part.* >joined")
    require(command(c, "busybox cmp -s abc joined; echo $?") == "0", "split did not round-trip the input")
    command(c, "printf 'a\\nMARK\\nz\\n' >cs")
    require(command(c, "csplit cs '/^MARK$/'") == "2\n7", "unexpected csplit output sizes")
    command(c, r"printf '\000\377\001' >raw")
    require(command(c, "od -An -tx1 -v raw").strip() == "00 ff 01", "unexpected od output")
    command(c, "printf abc >hash")
    for expression, expected in (
        ("sha512sum hash", "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a"
         "2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f  hash"),
        ("b2sum hash", "ba80a53f981c4d0d6a2797b69f12f6e94c212f14685ac4b74b12bb6fdbffa2d1"
         "7d87c5392aab792dc252d5de4533cc9518d38aa8dbf1925ab92386edd4009923  hash"),
    ):
        applet = expression.split()[0]
        require(not command(c, f"{expression} >digest"), f"{applet} failed")
        # A full 512-bit digest would wrap in the console.
        observed = command(c, "cut -c1-64 digest") + command(c, "cut -c65- digest")
        require(observed == expected, f"unexpected output for {expression!r}")
        require(command(c, f"{applet} -c digest") == "hash: OK", f"{applet} could not check its file")
    c.snapshot("file-commands")
    require(not command(c, "cd .."), "cannot leave uutils-check")
    print("PASS split, csplit, od, sha512sum, b2sum and Nith plan", flush=True)


def run(work, args):
    expected = os.environ.get("NIXITH_EXPECT_UUTILS")
    require(expected is None or expected in {str(size) for size in SUPPORTED_COUNTS},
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
            check_tee_failover(c)
            foot_applet = "cat"
            if count >= TEXT_COUNT:
                check_text_commands(c)
                foot_applet = "fold"
            if count >= ADDITIONAL_TEXT_COUNT:
                check_additional_text_commands(c)
                foot_applet = "tac"
            if count >= len(COMMANDS):
                check_session_commands(c)
                foot_applet = "arch"
            if count >= len(EXPANDED_COMMANDS):
                check_extra_commands(c)
                foot_applet = "numfmt"
            if count == len(WITH_FILES):
                check_file_commands(c)
                foot_applet = "sha512sum"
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
