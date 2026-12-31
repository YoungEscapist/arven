#!/usr/bin/env python3
"""PAM admission and recovery on an anonymous, network-free encrypted system disk."""
from contextlib import ExitStack
import mmap
import os
import secrets

from vm_console_account import menu
from vm_console_install import command, entry, require
from vm_console_refuse import wait_prompt
from vm_workstation import Workstation
from vm_workstation_personal import setup

SUCCESS = "NX-PAM-LOGIN auth and account accepted"
BLOCKED = "NX-PAM-LOGIN account refused"


def run(work, args):
    kind = os.environ.get("NIXITH_LOGIN_CASE", "normal")
    require(kind in ("normal", "rename", "deny"), "bad login fixture")
    installer = setup
    name = "demo"
    host = "nixith-next"
    if kind == "rename":
        from vm_installer_tui import setup as installer
        name, host = "anna", "mintbox"
    prompt = name + "@" + host
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, refuse=kind == "normal", setup=installer)
        original = machine.password
        wrong = secrets.token_hex(8)
        updated = secrets.token_hex(9)
        denied = kind == "deny"

        def clean(text):
            require(all(s not in text for s in (original, machine.phrase, wrong, updated, "$argon2id$")),
                    "test secret visible in console")
            return text

        def refused(c, token, *, account=False):
            # The hidden input leaves the old prompt on screen until PAM
            # finishes. Under TCG a screenshot can still show that prompt.
            before = clean(c.text()).count("Login failed.")
            c.line(token)
            clean(c.wait("Login failed.", timeout=90 if args.tcg else 25))
            wait_prompt(c, "Password:")
            screen = clean(c.text())
            require(screen.count("Login failed.") == before + 1, "missing fresh login failure")
            require(SUCCESS not in screen and "nixith>" not in screen
                    and "New password:" not in screen and "Temporary profile." not in screen,
                    "denied attempt created a session")
            require(screen.count(BLOCKED) == (before + 1 if account else 0), "unexpected account decision")

        def authenticated(c, token):
            c.line(token)
            clean(c.wait(SUCCESS, timeout=90 if args.tcg else 25))

        def first(c):
            clean(c.wait("Local login   " + name))
            refused(c, wrong)
            authenticated(c, original)
            c.wait("Type view, apply or Enter to keep a draft", timeout=140 if args.tcg else 60)
            c.line("")
            clean(c.wait("Draft kept."))

        def safe(c):
            menu(c, "safe")
            refused(c, wrong)
            menu(c, "safe")
            authenticated(c, original)

        def change(c):
            menu(c, "passwd")
            refused(c, wrong)
            menu(c, "passwd")
            authenticated(c, original)
            wait_prompt(c, "New password:")
            c.line(updated)
            wait_prompt(c, "Confirm password:")
            c.line(updated)
            clean(c.wait("Password changed."))

        def after_change(c):
            refused(c, original)
            authenticated(c, updated)

        def account_denial(c):
            # Reject a correct password *after* verification, then check the
            # same account gate for the recovery and password-change menus.
            refused(c, original, account=True)
            menu(c, "safe")
            refused(c, original, account=True)
            menu(c, "passwd")
            c.line(original)
            screen = clean(c.wait("too many attempts", timeout=60))
            require(screen.count(BLOCKED) == 3 and screen.count("Login failed.") == 3
                    and SUCCESS not in screen and "New password:" not in screen
                    and "Temporary profile." not in screen and "nixith>" not in screen,
                    "a session path ignored a denied account")

        if denied:
            cases = [account_denial]
        elif kind == "rename":
            cases = [first, change, after_change]
        else:
            cases = [first, safe, change, after_change]
        for task in cases:
            with machine.guest(login_test=task, refused=denied) as c:
                if denied:
                    c.snapshot("account-denied")
                else:
                    screen = clean(c.wait(prompt + " nixith>", timeout=120 if args.tcg else 60))
                    require(("Temporary profile." in screen) == (task is safe), "wrong recovery path")
                    require((f"Welcome, {name}." in screen) == (task is not safe), "wrong account greeting")

                    def check(cmd, expected=None):
                        text = clean(command(c, cmd)).removesuffix(prompt).rstrip()
                        if expected is not None:
                            require(text == expected, "wrong login session state for " + cmd)
                        return text

                    check("id -u", "1000")
                    check("uname -r", "7.4.0")
                    check("cat /proc/1/comm", "ninit")
                    check('echo "$USER $LOGNAME $HOME"', f"{name} {name} /home/{name}")
                    check("test ! -r /state/password && echo private", "private")
                    check("test ! -e /etc/shadow && test ! -e /bin/sudo && echo isolated", "isolated")
                    if task is first:
                        check("echo retained >login-note", "")
                        require("Package generation 2" in check("nixith apply"), "first draft failed")
                    check("cat login-note", "retained")
                    generation = 1 if task is safe else 2
                    require(f"generation {generation} verified" in check("nit verify"), "wrong generation")
                    if task is safe:
                        check("test -d /saved-profile && echo saved", "saved")
                    if task is after_change or task is first:
                        if kind == "rename":
                            check("doas-rs check", "deny: subject and uid do not match the account database")
                            check("doas-rs check >/dev/null 2>&1 || echo $?", "2")
                        else:
                            check("doas-rs check", "valid simulation: doas-rs (3 rules)")
                    c.snapshot(task.__name__)
                clean(c.text())
            with mmap.mmap(machine.disk, 0, access=mmap.ACCESS_READ) as media:
                for value in (original, updated, wrong, machine.phrase, "$argon2id$"):
                    require(media.find(value.encode()) == -1, "test credential visible on the disk")
            print("PASS", kind, task.__name__, "encrypted disk closed, no test secret observed")
    print("PASS isolated installed login", kind, "boots", len(cases))


if __name__ == "__main__":
    entry(__doc__, run)
