#!/usr/bin/env python3
"""A local verification verdict after login, with no command runner or privilege grant."""
from contextlib import ExitStack
import mmap
import os
import re
import secrets
import time

from vm_console_account import menu
from vm_console_install import command, entry, require
from vm_console_refuse import wait_prompt
from vm_workstation import Workstation
from vm_workstation_personal import setup

PROMPT = "doas-rs test password:"
VERIFIED = "Verified only. PAM accepted. Rust + Rattle 544/544. UID 1000. No command ran."
REFUSED = "Authentication refused. No command ran."
BLOCKED = "Account refused. No command ran."
CANCEL = "Cancelled. No command ran."
DENY = "Denied before PAM. No command ran."
UNAVAILABLE = "Verification unavailable. No command ran."
EXPIRED = "Request ended. Input discarded. Press Enter to return."
VERIFY = "doas-rs-verify -- "


def run(work, args):
    kind = os.environ.get("NIXITH_VERIFY_CASE", "normal")
    require(kind in ("normal", "terminal", "deny", "rename", "account-change", "policy-change"), "unknown verification case")
    installer = setup
    account, host = "demo", "nixith-next"
    if kind == "rename":
        from vm_installer_tui import setup as installer
        account, host = "anna", "mintbox"
    title = f"{account}@{host}"
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=installer)
        original = machine.password
        changed = secrets.token_hex(10)
        wrong = secrets.token_hex(8)
        partial = secrets.token_hex(7)
        sensitive = (machine.phrase, original, changed, wrong, partial, "$argon2id$")

        def clean(text):
            require(all(value not in text for value in sensitive), "test credential visible")
            return text

        def first(c):
            c.line(original)
            screen = clean(c.wait("Type view, apply or Enter to keep a draft", timeout=140 if args.tcg else 65))
            require("NX-PAM-LOGIN " not in screen, "unexpected PAM login instead of stock login")
            c.line("")
            clean(c.wait("Draft kept."))

        def change(c):
            menu(c, "passwd")
            c.line(original)
            wait_prompt(c, "New password:")
            c.line(changed)
            wait_prompt(c, "Confirm password:")
            c.line(changed)
            clean(c.wait("Password changed."))

        def again(c):
            c.line(changed)

        boots = (first, change, again) if kind == "normal" else (first,)
        for login in boots:
            with machine.guest(login_test=login, verification=True) as c:
                screen = clean(c.wait(title + " nixith>", timeout=125 if args.tcg else 60))
                require("Welcome, " + account + "." in screen and PROMPT not in screen,
                        "unexpected admission interaction")

                def check(cmd, expected=None):
                    result = clean(command(c, cmd)).removesuffix(title).rstrip()
                    if expected is not None:
                        require(result == expected, f"unexpected result for {cmd} ({result!r})")
                    return result

                def control(key):
                    require(key in ("c", "d", "u"), "unknown control key")
                    c.monitor._execute("send-key", keys=[dict(type="qcode", data=k) for k in ("ctrl", key)],
                                       **{"hold-time": 30})
                    time.sleep(0.12)

                def ask(query, token, result, status, mode="submit"):
                    # Only send an ephemeral test answer after the exact
                    # hidden-input prompt for this newly echoed command.
                    c.line(r"printf '\033[H\033[2J'")
                    c.wait(title + " nixith>")
                    cmd = VERIFY + query
                    c.line(cmd)
                    limit = time.monotonic() + 15
                    while time.monotonic() < limit:
                        text = clean(c.text())
                        if ("nixith> " + cmd + "\n") in text:
                            if text.endswith(PROMPT):
                                break
                            require(not text.endswith("nixith>"), "challenge missing")
                        time.sleep(0.1)
                    else:
                        raise TimeoutError("no verification prompt")
                    extra = []
                    if mode == "submit":
                        c.line(token)
                    elif mode in ("c", "d", "u", "expiry"):
                        c.type_text(partial)
                        require(clean(c.text()).endswith(PROMPT), "partial input visible")
                        if mode == "expiry":
                            ended = clean(c.wait(EXPIRED, timeout=72 if args.tcg else 65))
                            require(ended.splitlines() == [title + " nixith> " + cmd, PROMPT, EXPIRED],
                                    "request did not end in hidden mode")
                            c.snapshot("expired")
                            extra = [EXPIRED]
                            c.line(token)
                        else:
                            control(mode)
                            if mode == "u":
                                require(clean(c.text()).endswith(PROMPT), "unexpected end after Ctrl+U")
                                c.type_text(token + "x")
                                c.monitor.key("backspace")
                                c.monitor.key("ret")
                    else:
                        raise ValueError("unknown verification input")
                    deadline = time.monotonic() + 35
                    # The bottom prompt may already be visible in a partially
                    # painted framebuffer. Require the exact complete screen.
                    expected = [title + " nixith> " + cmd, PROMPT, *extra, result, title + " nixith>"]
                    while time.monotonic() < deadline:
                        if clean(c.text()).splitlines() == expected:
                            break
                        time.sleep(0.1)
                    else:
                        raise TimeoutError("no complete verification result")
                    check("echo $?", str(status))
                    check("id -u", "1000")

                check("uname -r", "7.4.0")
                check("cat /proc/1/comm", "ninit")
                check("id -u", "1000")
                require(re.fullmatch(r"NoNewPrivs:\s+1", check("busybox grep NoNewPrivs /proc/self/status")),
                        "wrong session isolation")
                check("busybox stat -c '%u %g %a' /run/nx-verify.sock", "0 1000 660")
                check("busybox stat -c '%u %a' /bin/doas-rs-verify", "0 755")
                check("busybox stat -c '%u %a' /libexec/nixith/nx-verify-service", "0 700")
                check("test ! -x /libexec/nixith/nx-verify-service && echo private", "private")
                check("test ! -r /state/password && test ! -e /bin/sudo && echo ok", "ok")
                check("test ! -e /libexec/nixith/identity && echo ok", "ok")
                if login is first:
                    check(VERIFY + "/bin/sh", DENY)
                    check("echo $?", "2")
                    check(VERIFY + "/bin/id -g", DENY)
                    check("echo $?", "2")
                    check(VERIFY + "/bin/id -u extra", UNAVAILABLE)
                    check(VERIFY + "/bin/id -u </dev/null", UNAVAILABLE)
                    check("doas-rs-verify --serve", UNAVAILABLE)
                    print("PASS denied shell, changed arguments, redirected input and wrong service identity")
                if kind == "rename":
                    check("doas-rs check", "deny: subject and uid do not match the account database")
                    check(VERIFY + "/bin/id -u", DENY)
                    check("USER=demo LOGNAME=demo " + VERIFY + "/bin/uname -r", DENY)
                    check("id -u", "1000")
                else:
                    check("doas-rs check", "valid simulation: doas-rs (3 rules)")
                    if kind in ("account-change", "policy-change"):
                        account_record = kind == "account-change"
                        path = "/run/nixith-settings/user" if account_record else "/etc/nixith/access.plan"
                        check("rec=" + path, "")

                        def stamp():
                            fields = check("busybox stat -c '%i %s %a %u %g %Y %Z' $rec").split()
                            require(len(fields) == 7 and all(v.isdigit() for v in fields), "missing file stamp")
                            digest = check("sha256sum $rec").split()[0]
                            require(re.fullmatch(r"[a-f0-9]{64}", digest), "bad test record checksum")
                            return (fields[:-1], digest), int(fields[-1])

                        before, old = stamp()
                        ask("/bin/id -u", wrong, REFUSED, 3)
                        require(stamp() == (before, old), "account check before authentication")
                        ask("/bin/id -u", original, BLOCKED if account_record else REFUSED, 3)
                        c.snapshot("stale")
                        after, new = stamp()
                        require(old != new and before == after, "expected only a change of ctime")
                        check("doas-rs check", "valid simulation: doas-rs (3 rules)")
                        print("PASS", kind, "ctime changed only after correct authentication, stale request refused")
                    elif kind == "deny":
                        ask("/bin/id -u", wrong, REFUSED, 3)
                        ask("/bin/id -u", original, BLOCKED, 3)
                    elif kind == "terminal":
                        options = "busybox stty -g | sha256sum"
                        initial = check(options)
                        require(re.fullmatch(r"[a-f0-9]{64}  -", initial), "unable to measure tty settings")
                        for mode in ("c", "d"):
                            ask("/bin/id -u", "", CANCEL, 3, mode)
                            check(options, initial)
                        c.snapshot("cancel")
                        ask("/bin/id -u", "bad", UNAVAILABLE, 2)
                        check(options, initial)
                        ask("/bin/id -u", original, VERIFIED, 0, "u")
                        check(options, initial)
                        print("PASS Ctrl+C, Ctrl+D, short input, Ctrl+U, Backspace and tty restore", flush=True)
                        ask("/bin/id -u", wrong, UNAVAILABLE, 2, "expiry")
                        check(options, initial)
                        c.snapshot("discarded")
                        ask("/bin/id -u", wrong, REFUSED, 3)
                        ask("/bin/id -u", original, VERIFIED, 0)
                        check(options, initial)
                        c.snapshot("retry")
                        print("PASS expired request, discarded remainder, fresh refusal and retry, tty restore")
                    elif login is first:
                        ask("/bin/id -u", "", CANCEL, 3)
                        ask("/bin/id -u", wrong, REFUSED, 3)
                        ask("/bin/id -u", original, VERIFIED, 0)
                        c.snapshot("verified")
                        ask("/bin/id -u", wrong, REFUSED, 3)
                        ask("/bin/uname -r", original, VERIFIED, 0)
                    else:
                        ask("/bin/id -u", original, REFUSED, 3)
                        ask("/bin/id -u", changed, VERIFIED, 0)
                require("generation 1 verified" in check("nit verify"), "verification changed packages")
                clean(c.text())
                c.snapshot(login.__name__)
            with mmap.mmap(machine.disk, 0, access=mmap.ACCESS_READ) as media:
                require(all(media.find(value.encode()) == -1 for value in sensitive),
                        "test credential observed on encrypted medium")
            print("PASS", kind, login.__name__, "UID 1000, no action, encrypted disk closed")
    print("PASS installed Rust + Rattle verification", kind, len(boots), "boots")


if __name__ == "__main__":
    entry(__doc__, run)
