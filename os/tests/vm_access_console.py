#!/usr/bin/env python3
"""Exercise both keyboard menus over separate, private serial ports."""
import argparse
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess as sp
import sys
import tempfile

from boot import Serial
import access_console as app
from vm_universal import require

PROMPT = "access › \x1b[0m".encode()
RESET = b"\x1b[0m\x1b[2J\x1b[H"
CHALLENGE = re.compile(r"\blab-[0-9]{6}\b")


def session(command, work, name, tcg, via_project=False):
    binary = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, "set QEMU to the local emulator")
    env = {"PATH": os.environ["PATH"], "HOME": str(work), "QEMU": str(Path(binary).absolute()), "LC_ALL": "C"}
    args = ["--tcg"] if tcg else []
    if via_project:
        source = "access-service.nith" if name == "doas-rs" else "access-sudo.nith"
        args += ["--project", Path(__file__).resolve().parents[1] / "configs/console" / source]
    elif name != "doas-rs":
        args += ["--provider", name]
    p = sp.Popen([*command, *args], cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT,
                 start_new_session=True)
    s = Serial(p)
    doas = name == "doas-rs"
    question = b"doas-rs test password: " if doas else b"[sudo: Access Lab] Password: "
    stage = "boot"
    verifier = None
    restarts = 0

    def press(key):
        p.stdin.write(key.encode("ascii"))
        p.stdin.flush()

    def screen(expected, n=None, *, answer=None, restarted=False):
        nonlocal verifier, restarts
        data = s.wait(PROMPT, 90 if tcg else 25)
        require(data.count(RESET) == 1, "one redraw per operation required")
        previous, raw = data.split(RESET)
        require(question not in previous and (not answer or answer.encode() not in previous),
                "unexpected prompt or terminal echo")
        text = re.sub(rb"\x1b\[[0-9;]*m", b"", raw).decode("utf-8")
        require(expected in text and "demo UID 1000" in text and name in text and "PID 1 ninit" in text
                and "Linux 7.4.0" in text, "missing expected menu state")
        require(len(text.splitlines()) <= 22 and max(map(len, text.splitlines())) <= 78, "oversize menu")
        codes = CHALLENGE.findall(text)
        if n is None:
            require(not codes and "access = {" in text and f"provider = {name}" in text, "wrong Nith excerpt")
            return text
        require(("Rust + Rattle  544/544" in text) == doas, "incorrect verifier checks")
        require(f"Выполнено  {n} " in text or f"Completed  {n} " in text, "wrong invocation count")
        if doas:
            matches = re.findall(r"nx-verifier  PID ([1-9][0-9]*)    (?:Перезапуски|Restarts)  ([0-9]+)", text)
            require(len(matches) == 1 and int(matches[0][0]) > 1, "missing live verifier PID")
            pid, observed = map(int, matches[0])
            if restarted:
                require(verifier is not None and pid != verifier, "verifier PID did not change")
                restarts += 1
            else:
                require(verifier in (None, pid), "unexpected verifier change")
            require(observed == restarts, "incorrect verifier restart count")
            verifier = pid
        else:
            require("nx-verifier" not in text and "Restart verifier" not in text
                    and "Перезапустить службу" not in text, "unexpected service in sudo-rs guest")
        require(len(codes) == 1, "expected one temporary public code")
        return codes[0]

    def step(key, expected, n=None):
        nonlocal stage
        stage = expected
        press(key)
        return screen(expected, n, restarted=key == "6")

    def verify(code, success, n, label):
        nonlocal stage
        stage = label
        press("1")
        s.wait(question, 80 if tcg else 15)
        s.send(code)
        return screen("Diagnostic UID 0, GID 0. Your UID is still 1000." if success else "Denied.", n, answer=code)

    try:
        code = screen("Не вводите личные пароли", 0)
        if tcg:
            require(b"tcg" in s.data, "expected CPU emulation")
        require(step("l", "Never type a personal password", 0) == code, "unexpected rotation")
        rule = step("i", 'permit = [["demo", "root", "/libexec/nixith/identity", "--uid"]]')
        require(('deny = [["demo", "root", "/bin/sh"]]' in rule) == doas, "incorrect deny rule")
        step("6i", "Try without a code", 0)
        verify("", False, 0, "empty input")
        verify("wrong-synthetic-value", False, 0, "wrong code")
        verify(code, True, 1, "first identity")
        if doas:
            require(step("6", "Verifier restarted.", 1) == code, "unexpected rotation on restart")
        step("2", "Refused without a code.", 1)
        print(f"PASS {name} UID 1000 menu, RU/EN, Nith, wrong code, completed identity, fresh code required")
        newer = step("3", "Code rotated.", 1)
        require(code != newer, "same challenge after rotation")
        verify(code, False, 1, "stale code")
        verify(newer, True, 2, "replacement code")
        step("4", "Account locked.", 2)
        verify(newer, False, 2, "locked account")
        require(step("3", "Account locked.", 2) == newer, "code changed while locked")
        step("4", "The demo account is active again.", 2)
        step("5", "Action disabled.", 2)
        if doas:
            require(step("6", "Verifier restarted.", 2) == newer, "revocation lost on restart")
            rule = step("i", "deny = [")
            require('["demo", "root", "/libexec/nixith/identity", "--uid"]' in rule
                    and "permit =" not in rule, "stale permit on screen")
            step("i", "Restore the Nith rule", 2)
            step("1", "Denied.", 2)
        else:
            verify(newer, False, 2, "session guard")
        step("2", "Refused without a code.", 2)
        step("5", "Action enabled.", 2)
        verify(newer, True, 3, "restored access")
        step("l" if doas else "6l", "Ваш UID остался 1000.", 3)
        if doas:
            require(restarts == 2, "wrong final restart count")
            print("PASS ninit kept one verifier across requests, changed PID twice and retained the revoked rule")
        print(f"PASS {name} code change, old code rejected, account lock, " +
              ("revoked Nith permission" if doas else "denied PAM session") + ", restored access")
        stage = "poweroff"
        press("q")
        s.wait(b"Access Lab  /  RAM session closed.")
        s.wait(b"NIXITH-SHUTDOWN")
        require(p.wait(timeout=20) == 0, "unclean poweroff")
        require(b"wrong-synthetic-value" not in s.data and b"$argon2" not in s.data
                and b"panicked at " not in s.data and b"stopped at " not in s.data,
                "unexpected diagnostics or input echo")
        require(not list(work.iterdir()), "unexpected files on host")
        print(f"PASS {name} hidden input, clean shutdown and no host state", flush=True)
    except Exception as error:
        # Never paste a console transcript, enrollment or prompt input.
        raise RuntimeError(f"{name}, {stage}: {error}") from None
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait(timeout=10)
        p.stdin.close()
        p.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--via-project", action="store_true")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary account")
    command = [sys.executable, "-I", str(args.archive.resolve(strict=True))]
    with tempfile.TemporaryDirectory(prefix="access-console-") as directory:
        work = Path(directory)
        for provider in app.PROVIDERS:
            session(command, work, provider, args.tcg, args.via_project)


if __name__ == "__main__":
    main()
