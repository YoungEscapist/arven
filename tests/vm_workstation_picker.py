#!/usr/bin/env python3
"""Exercise the installed package picker on a disposable encrypted Workstation."""
from contextlib import ExitStack
import os
import time

import console_text
from installer_guest import keys
from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_personal import setup
from vm_workstation_stage import PROMPT, worker

BASE = {"hello", "ripgrep"}
CHOICES = {"fd", "file", "fzf", "hello", "hyperfine", "jq", "micro", "ripgrep", "tree", "which"}


def states(check, active, selected):
    output = check("nixith packages --list", None).splitlines()
    require(output[0].split() == ["package", "active", "draft", "base"], "wrong column names")
    rows = [line.split() for line in output[1:]]
    require([r[0] for r in rows] == sorted(CHOICES), f"unexpected catalogue {rows!r}")
    require({name for name, value, _, _ in rows if value == "yes"} == active, "wrong active selection")
    require({name for name, _, role, _ in rows if role == "required"} == selected, "wrong draft")
    require({name for name, _, _, fixed in rows if fixed == "yes"} == BASE, "wrong base")


def open_picker(c):
    c.line("nixith packages")
    return c.wait("Personal packages")


def finish(c, marker="Cancelled. Draft unchanged.", key="esc"):
    keys(c, key)
    # The first VGA frame after leaving the alternate screen may still
    # contain an old shell prompt. Require the current result first.
    c.wait(marker)
    screen = c.wait(PROMPT + " nixith>")
    require(marker in screen, f"missing {marker!r} in {screen!r}")
    return screen


def interfaces(c, check):
    states(check, BASE, BASE | {"fd", "jq"})
    check("f=profile.nith")
    check("busybox cp $f pristine")
    check("i=$(stat -c %i $f)")
    check("nixith packages </dev/null >/dev/null 2>&1 || echo refused", "refused")
    check("nixith packages --apply 2>/dev/null || echo refused", "refused")
    screen = open_picker(c)
    require("Local catalogue" in screen and all(name in screen for name in CHOICES),
            f"missing choices {screen!r}")
    keys(c, "ret")
    c.wait("draft already has this selection")
    keys(c, "h e l l o spc")
    c.wait("base profile needs this package")
    keys(c, "z")
    c.wait("No matches.")
    finish(c)
    open_picker(c)
    keys(c, "t r e e spc ret")
    screen = c.wait("Review changes")
    require("+ tree" in screen and "ripgrep" not in screen, "review did not isolate the changes")
    keys(c, "left")
    c.wait("Personal packages")
    keys(c, "ret")
    c.wait("Review changes")
    finish(c)
    check('test "$i" = "$(stat -c %i $f)" && busybox cmp $f pristine && echo kept', "kept")
    print("PASS list, terminal guard, base, empty search, edit and review cancellation kept inode and bytes")


def choose(c, check):
    interfaces(c, check)
    pid = worker(check)
    check("busybox sed -i s/86400/86399/ $f")
    check("echo '# my settings' >>$f")
    check("busybox tail -n +2 $f >services")
    open_picker(c)
    # All selected names must survive filter changes, including names absent
    # from both package lists. The review must show the unfiltered delta.
    keys(c, "j q spc backspace backspace")
    keys(c, "w h i c h spc")
    keys(c, "backspace backspace backspace backspace backspace")
    keys(c, "t r e e spc")
    keys(c, "backspace backspace backspace backspace")
    c.wait("+2   -1")
    aliases = {}
    console_text.load_installer_font(aliases=aliases)
    russian = str.maketrans(aliases)
    keys(c, "tab")
    c.wait("Личные пакеты".translate(russian))
    c.snapshot("packages")
    keys(c, "ret")
    review = c.wait("Проверка изменений".translate(russian))
    for label in ("+ tree", "+ which", "- jq", "F10"):
        require(label in review, f"missing {label} on review")
    c.snapshot("review")
    keys(c, "tab")
    c.wait("Review changes")
    output = finish(c, "Saved ~/profile.nith. Active session unchanged.", "f10")
    for marker in ("- jq", "+ tree", "+ which", "nixith plan", "nixith apply"):
        require(marker in output, f"missing confirmation {marker}")
    check("stat -c %a $f", "600")
    check("busybox tail -n +2 $f | busybox cmp services - && echo kept", "kept")
    check("busybox cp $f staged")
    states(check, BASE, BASE | {"fd", "tree", "which"})
    plan = check("nixith plan", None)
    for name in ("+ fd", "+ tree", "+ which", "stop worker", "start worker"):
        require(name in plan, f"missing from plan: {name}")
    require(worker(check) == pid, "saving activated the pending service")
    c.snapshot("saved")
    check("command -v tree || echo inactive", "inactive")
    require("Package generation 2" in check("nixith apply", None), "apply failed")
    require(worker(check) != pid, "service change was not activated")
    print("PASS bilingual edit and review, selected fd/tree/which, preserved comments, activation only on apply")


def active(c, check, boot):
    selected = BASE | {"fd", "tree", "which"}
    states(check, selected, selected)
    require("generation 2 verified" in check("nit verify", None), "wrong active generation")
    require("tree " in check("tree --version", None), "tree unavailable")
    check("command -v jq || echo absent", "absent")
    check("busybox cmp staged profile.nith && echo retained", "retained")
    if boot == 1:
        c.snapshot("applied")
    else:
        require("Package generation 1" in check("nixith rollback", None), "rollback failed")
        states(check, BASE, selected)
        check("busybox cmp staged profile.nith && echo retained", "retained")
        check("command -v tree || echo absent", "absent")
        check("cat /run/nixith-settings/personal", "fd,jq")
        check("doas-rs check", "valid simulation: doas-rs (3 rules)")
        c.snapshot("rollback")
        print("PASS reboot, rollback to original programs, retained draft, stable installer and access choices")


def guard_cases(c, check):
    check("f=profile.nith")
    check("busybox cp $f pristine")
    check("busybox ln $f alias")
    check("nixith packages --list >/dev/null 2>&1 || echo refused", "refused")
    check("busybox rm alias")
    check("busybox mv $f saved && busybox ln -s saved $f")
    check("nixith packages 2>/dev/null || echo refused", "refused")
    check("test -L $f && busybox cmp saved pristine && echo kept", "kept")
    check("busybox rm $f && busybox mv saved $f")
    check("""busybox sed -i 's|"/bin/busybox", "sleep"| "pkg:jq/jq"|' $f""")
    check("busybox cp $f needs-jq")
    check("nixith plan >/dev/null && echo ready", "ready")
    open_picker(c)
    keys(c, "j q spc ret")
    c.wait("Check failed.")
    finish(c)
    check("busybox cmp needs-jq $f && echo kept", "kept")
    check("busybox cp pristine $f")
    print("PASS links refused, service requiring jq blocked removal before confirmation")

    # The second guest process attempts a coordinated write and then emulates
    # a manual editor that ignores the transaction lock. No host paths are used.
    check("echo '# outside editor' >>pristine")
    check("echo 'sleep 5' >edit")
    check("echo 'nixith add tree >conflict 2>&1' >>edit")
    check("echo 'busybox cp pristine profile.nith' >>edit")
    c.line("sh edit </dev/null >/dev/null 2>&1 & nixith packages")
    c.wait("Personal packages")
    keys(c, "f d spc ret")
    c.wait("Review changes")
    time.sleep(6)
    finish(c, "personal draft changed", "f10")
    check("busybox grep -q 'another system change' conflict && echo locked", "locked")
    check("busybox cmp pristine $f && echo kept", "kept")
    check("nixith plan >/dev/null && echo ready", "ready")
    states(check, BASE, BASE | {"fd", "jq"})
    print("PASS lock excluded a second client and editor change invalidated a checked draft")


def run(work, args):
    negative = os.environ.get("NIXITH_PICKER_NEGATIVE") == "1"
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in ((1,) if negative else (1, 2)):
            with machine.guest(desktop=True) as c:
                if boot == 1:
                    c.wait("Type view, apply or Enter to keep a draft", timeout=130 if args.tcg else 60)
                    c.line("")
                    c.wait("Draft kept.")
                c.wait(PROMPT + " nixith>", timeout=120 if args.tcg else 50)

                def check(cmd, expected=""):
                    text = command(c, cmd).removesuffix(PROMPT).rstrip()
                    if expected is not None:
                        require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")
                    return text

                check("uname -r", "7.4.0")
                check("cat /proc/1/comm", "ninit")
                check("id -u", "1000")
                if negative:
                    guard_cases(c, check)
                else:
                    if boot == 1:
                        choose(c, check)
                    active(c, check, boot)


if __name__ == "__main__":
    entry(__doc__, run)
