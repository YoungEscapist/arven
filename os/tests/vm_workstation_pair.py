#!/usr/bin/env python3
"""Check PAM login and verdict-only verification on isolated System r16 or r21 guests."""
from contextlib import ExitStack
import mmap
import os
from pathlib import Path
import re
import secrets
import tempfile
import time

from vm_console_account import menu
from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_brush import identity as shell_identity
from vm_workstation_login import BLOCKED as LOGIN_BLOCKED, SUCCESS as LOGIN_ACCEPTED
from vm_workstation_personal import setup
from vm_workstation_verify import BLOCKED, DENY, PROMPT, REFUSED, VERIFIED, VERIFY


TITLE = "demo@nixith-next"
SHELL = TITLE + " nixith>"
PERMITTED = "/bin/id -u"
PROHIBITED = "/bin/id -g"


def wait_for(c, ready, marker, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        require(c.proc.poll() is None, "guest exited while waiting for " + marker)
        screen = c.text()
        if ready(screen):
            return screen
        time.sleep(0.1)
    raise TimeoutError("no " + marker)


def submit(c, prompt, token):
    wait_for(c, lambda screen: screen.endswith(prompt), prompt)
    c.type_text(token)
    require(c.text().endswith(prompt), "input was not hidden")
    c.monitor.key("ret")


def check(c, cmd, expected=None):
    text = command(c, cmd).removesuffix(TITLE).rstrip()
    if expected is not None:
        require(text == expected, "unexpected result for " + cmd)
    return text


def session(c):
    settings = check(c, "busybox grep -E '^(Uid|Gid|NoNewPrivs):' /proc/self/status")
    require(re.fullmatch(r"Uid:\s+1000\s+1000\s+1000\s+1000\n"
                         r"Gid:\s+1000\s+1000\s+1000\s+1000\nNoNewPrivs:\s+1", settings),
            "unexpected session credentials")
    check(c, "cat /proc/sys/kernel/osrelease", "7.4.0")
    check(c, "cat /proc/1/comm", "ninit")
    check(c, "test ! -r /state/password && test ! -e /etc/shadow && echo private", "private")


def audit_request(c):
    # Keep the echoed command and status on one line with the full prompt.
    check(c, "q='doas-rs audit-self --request'", "")
    check(c, "p=/etc/nixith/access.plan", "")
    report = check(c, "$q --compare $p -- /bin/id -u; echo $?")
    require(report == (
        "Installed vs proposed\n"
        "Simulation only  uid=1000  provider=doas-rs -> doas-rs\n"
        "Rust + Rattle  before=16  after=16  engine-mismatches=0\n"
        "One request  before=authenticate  after=authenticate\n"
        "request-changed=false\n0"
    ), "unexpected private request audit or exit status")
    session(c)


def doctor(c, *, brush):
    c.line(r"printf '\033[H\033[2J'")
    wait_for(c, lambda screen: screen == SHELL, "cleared console")
    report = check(c, "nixith system doctor; echo $?")
    require(report.endswith("\n0") and report.count("[ok]") == 10 and "[!!]" not in report
            and "Rust + Rattle agree" in report and TITLE not in report, "unexpected doctor report")
    if brush:
        require("[ok] Session  network=dhcp  utilities=uutils  shell=brush" in report,
                "doctor did not confirm the Brush session")
    return report


def ask(c, query, verdict, status, evidence, *, token=None):
    c.line(r"printf '\033[H\033[2J'")
    wait_for(c, lambda screen: screen == SHELL, "cleared console")
    cmd = VERIFY + query
    echoed = SHELL + " " + cmd
    c.line(cmd)
    expected = [echoed]
    if token is not None:
        expected.append(PROMPT)
        wait_for(c, lambda screen: screen.splitlines() == expected, "fresh verification prompt")
        submit(c, PROMPT, token)
    expected.extend((verdict, SHELL))
    # Use only recognized constants in diagnostics, even when OCR sees unexpected text.
    known = {VERIFIED: "verified", REFUSED: "refused", DENY: "denied", BLOCKED: "blocked",
             "Verification unavailable. No command ran.": "unavailable",
             "Cancelled. No command ran.": "cancelled"}
    def complete(screen):
        lines = screen.splitlines()
        if lines == expected:
            return True
        if lines and lines[-1] == SHELL and len(lines) > 1:
            result = next((name for value, name in known.items() if value in lines), "unknown")
            raise ValueError(f"unexpected verification response: {result}, lines={len(lines)}")
        return False

    wait_for(c, complete, "complete verification verdict")
    # Save the exact checked frame, after clearing the previous interaction.
    c._frame.save(c.work / (evidence + ".png"))
    check(c, "echo $?", str(status))
    session(c)


def run(work, args):
    brush = os.environ.get("NIXITH_PAIR_BRUSH") == "1"
    kind = os.environ.get("NIXITH_PAIR_CASE", "normal")
    require(kind in ("normal", "login-deny", "verify-deny", "safe"), "unknown paired test case")
    changed = secrets.token_hex(10)
    sensitive = [changed, "$argon2id$"]
    login_timeout = 125 if args.tcg else 60
    with ExitStack() as stack:
        frames = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/dev/shm")))

        def guard(c):
            # Leave temporary OCR frames in memory. Persist no setup,
            # password-entry, or exception frames.
            c.monitor.work = frames
            read = c.text

            def text():
                screen = read()
                require(all(secret not in screen for secret in sensitive),
                        "test credential visible on the console")
                return screen

            def wait(marker, timeout=40):
                return wait_for(c, lambda screen: marker in screen, marker, timeout)

            c.text = text
            c.wait = wait
            c.snapshot = lambda _stem: None

        def install(c, installer_args, password, phrase):
            sensitive.extend((password, phrase))
            setup(c, installer_args, password, phrase)

        machine = Workstation(work, args, stack, setup=install, guard_console=guard)
        original = machine.password

        def accepted(c, token, prompt="Password:"):
            submit(c, prompt, token)
            c.wait(LOGIN_ACCEPTED, timeout=login_timeout)

        def first(c):
            accepted(c, original)
            c.wait("Type view, apply or Enter to keep a draft", timeout=140 if args.tcg else 65)
            c.line("")
            c.wait("Draft kept.")

        def change(c):
            menu(c, "passwd")
            accepted(c, original, "Current password:")
            submit(c, "New password:", changed)
            submit(c, "Confirm password:", changed)
            c.wait("Password changed.", timeout=login_timeout)

        def cold(c):
            accepted(c, changed if kind == "normal" else original)

        def safe(c):
            menu(c, "safe")
            accepted(c, original, "Current password:")

        def refused(c):
            for attempt in range(1, 4):
                submit(c, "Password:", original)
                if attempt < 3:
                    screen = wait_for(
                        c, lambda text: text.endswith("Password:") and text.count("Login failed.") >= attempt,
                        "fresh login refusal", login_timeout,
                    )
                else:
                    screen = c.wait("too many attempts", timeout=login_timeout)
                require(screen.count(LOGIN_BLOCKED) == screen.count("Login failed.") == attempt,
                        "correct password did not reach PAM account denial")
                require(all(marker not in screen for marker in (
                    LOGIN_ACCEPTED, "Welcome, demo.", "Temporary profile.", "nixith>", PROMPT,
                    "Type view, apply or Enter", "XDG_RUNTIME_DIR",
                )), "login account denial created a session")

        boots = {
            "normal": (first, change, cold),
            "login-deny": (refused,),
            "verify-deny": (first,),
            "safe": (first, safe, cold),
        }[kind]
        for login in boots:
            with machine.guest(login_test=login, paired=True, refused=login is refused) as c:
                if login is not refused:
                    screen = c.wait(SHELL, timeout=login_timeout)
                    require(PROMPT not in screen, "verification prompted before a request")
                    require(("Temporary profile." in screen) == (login is safe)
                            and ("Welcome, demo." in screen) == (login is not safe), "wrong session profile")
                    session(c)
                    if brush:
                        shell_identity(c, safe=login is safe)
                        if login is not safe:
                            audit_request(c)
                    if login is safe:
                        check(c, "test -f /run/safe-profile && echo temporary", "temporary")
                        ask(c, PERMITTED, DENY, 2, "safe-denied")
                    elif kind == "verify-deny":
                        before = doctor(c, brush=brush)
                        ask(c, PERMITTED, BLOCKED, 3, "verify-account-denied", token=original)
                        require(doctor(c, brush=brush) == before, "doctor changed after verification account denial")
                    else:
                        check(c, "test ! -e /run/safe-profile && echo normal", "normal")
                        if login is first and kind == "normal":
                            ask(c, PROHIBITED, DENY, 2, "policy-denied")
                        if login is change:
                            ask(c, PERMITTED, REFUSED, 3, "old-password-refused", token=original)
                        token = changed if kind == "normal" and login is not first else original
                        ask(c, PERMITTED, VERIFIED, 0, "verified-" + login.__name__, token=token)
                    require("generation 1 verified" in check(c, "nit verify"), "unexpected package state")
                    c.text()
            with mmap.mmap(machine.disk, 0, access=mmap.ACCESS_READ) as media:
                require(all(media.find(value.encode()) == -1 for value in sensitive),
                        "test credential visible on the closed encrypted disk")
            print("PASS", kind, login.__name__, "paired admission checks and encrypted shutdown", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
