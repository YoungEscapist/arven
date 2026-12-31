#!/usr/bin/env python3
"""Exercise Source Lab --choose in a private Linux PTY with an empty PATH."""

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import pty
import re
import select
import signal
import stat
import subprocess as sp
import sys
import tempfile
import termios
import time


TIMEOUT = 15
HOME_CURSOR = b"\x1b[H"
CLEAR_TO_END = b"\x1b[J"
TITLE = "NixithOS Next · Source Lab r7"
MENU = "Choose a project"
CONFIRM = "Save project?"
RU_MENU = "Выбор проекта"
RU_CONFIRM = "Сохранить проект?"
SYSTEMS = ("x86_64-linux", "aarch64-linux")
CHOICES = (("variant", "off"), ("variant", "on"), ("component", "off"), ("component", "on"))
ENTER = b"\r"
ESCAPE = b"\x1b"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def make_controlling_terminal():
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


class Chooser:
    def __init__(self, process, master, slave, initial, target):
        self.process = process
        self.master = master
        self.slave = slave
        self.initial = initial
        self.target = target
        self.output = bytearray()

    def send(self, keys):
        require(os.write(self.master, keys) == len(keys), "short write to PTY")

    def read(self, seconds):
        ready, _, _ = select.select([self.master], [], [], min(seconds, 0.1))
        if ready:
            self.output.extend(os.read(self.master, 4096))
            if len(self.output) > 65536:
                del self.output[:-65536]

    def fail(self, message):
        raise AssertionError(f"{self.target.name}: {message}, PTY tail={bytes(self.output[-240:])!r}")

    def frame(self, heading, selected):
        deadline = time.monotonic() + TIMEOUT
        while (remaining := deadline - time.monotonic()) > 0:
            end = self.output.find(CLEAR_TO_END)
            if end >= 0:
                start = self.output.rfind(HOME_CURSOR, 0, end)
                raw = self.output[start + len(HOME_CURSOR):end] if start >= 0 else b""
                del self.output[:end + len(CLEAR_TO_END)]
                if not raw:
                    continue
                if self.plain and re.search(rb"\x1b\[[0-9;]*m", raw):
                    self.fail("unexpected styles in NO_COLOR mode")
                frame = re.sub(r"\x1b\[[0-9;]*[mK]", "", raw.decode("utf-8"))
                if TITLE not in frame or heading not in frame:
                    self.fail(f"expected {heading!r}, frame tail={frame[-160:]!r}")
                if not re.search(rf"(?m)^\s*> {selected}(?![0-9])", frame):
                    self.fail(f"expected selection {selected}, frame tail={frame[-160:]!r}")
                return frame
            self.read(remaining)
            if self.process.poll() is not None and CLEAR_TO_END not in self.output:
                self.fail(f"exited {self.process.returncode} while awaiting {heading!r}")
        self.fail(f"timed out awaiting {heading!r}")

    def finish(self, expected):
        deadline = time.monotonic() + TIMEOUT
        while self.process.poll() is None and (remaining := deadline - time.monotonic()) > 0:
            self.read(remaining)
        if self.process.returncode != expected:
            self.read(0)
            self.fail(f"expected exit {expected}, got {self.process.returncode}")
        require(termios.tcgetattr(self.slave) == self.initial,
                f"{self.target.name}: terminal attributes not restored")


@contextmanager
def choose(command, work, env, target, system=None, cache=None):
    command = [*command, "--choose", str(target)]
    if system is not None:
        command.extend(("--system", system))
    if cache is not None:
        command.extend(("--cache", str(cache)))
    master, slave = pty.openpty()
    try:
        # Keep the slave open in the test to inspect its termios after the child exits.
        termios.tcsetwinsize(slave, (30, 100))
        initial = termios.tcgetattr(slave)
        with sp.Popen(command, cwd=work, env=env, stdin=slave, stdout=slave, stderr=slave,
                      preexec_fn=make_controlling_terminal, umask=0) as process:
            try:
                ui = Chooser(process, master, slave, initial, target)
                ui.plain = "NO_COLOR" in env
                yield ui
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=TIMEOUT)
    finally:
        os.close(slave)
        os.close(master)


def absent(target):
    require(not os.path.lexists(target), f"{target.name}: destination unexpectedly exists")


def from_cache(archive, work, target, system, cache, choice, names, reused):
    """Drive the real menu before a build and match the preview with the expected plan."""
    command = [sys.executable, "-I", archive]
    env = {"HOME": str(work), "TMPDIR": str(work), "PATH": str(work),
           "TERM": "xterm", "NO_COLOR": "1", "LC_ALL": "C.UTF-8"}
    index = CHOICES.index(choice) + 1
    with choose(command, work, env, target, system, cache) as ui:
        ui.frame(MENU, 1)
        if index != 1:
            ui.send(str(index).encode("ascii"))
            ui.frame(MENU, index)
        ui.send(ENTER)
        frame = ui.frame(CONFIRM, index)
        require(system in frame, "wrong target platform in menu")
        row = next(line for line in frame.splitlines() if line.strip().startswith("> "))
        require(row.split()[-1] == str(2 * (len(names) - len(reused))), "wrong guest count in menu")
        for label, files in (("Build", [n for n in names if n not in reused]),
                             ("Reuse", [n for n in names if n in reused])):
            require(f"{label:12}{', '.join(files) or '—'}" in frame, "incorrect selected dependencies")
        absent(target)
        ui.send(ENTER)
        ui.finish(0)


def publish_all(command, work, env, cache):
    for system in SYSTEMS:
        for index, (example, choice) in enumerate(CHOICES, 1):
            target = work / f"{system}-{example}-{choice}.nith"
            reference = sp.run([*command, "--print-options", choice, "--example", example,
                                "--system", system], input=b"", capture_output=True,
                               cwd=work, env=env, timeout=TIMEOUT)
            require(reference.returncode == 0 and reference.stdout and not reference.stderr,
                    f"{target.name}: --print-options failed: {reference.stderr[-240:]!r}")
            with choose(command, work, env, target, system, cache) as ui:
                ui.frame(MENU, 1)
                if index == 1:
                    ui.send(b"2")
                    ui.frame(MENU, 2)
                ui.send(str(index).encode("ascii"))
                ui.frame(MENU, index)
                ui.send(ENTER)
                ui.frame(CONFIRM, index)
                absent(target)
                ui.send(ENTER)
                ui.finish(0)
            info = target.lstat()
            require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600,
                    f"{target.name}: expected a regular file with mode 0600")
            require(target.read_bytes() == reference.stdout,
                    f"{target.name}: selection differs from --print-options")
    print("PASS all eight selections match --print-options with mode 0600")


def refuse_collisions(command, work, env):
    for late in (False, True):
        for symlink in (False, True):
            target = work / f"collision-{late}-{symlink}.nith"
            victim = target.with_name("untouched.nith") if symlink else target
            original = b"keep original bytes\n"
            if not late or symlink:
                victim.write_bytes(original)
            if not late and symlink:
                target.symlink_to(victim.name)
            with choose(command, work, env, target) as ui:
                if late:
                    ui.frame(MENU, 1)
                    ui.send(ENTER)
                    ui.frame(CONFIRM, 1)
                    absent(target)
                    if symlink:
                        target.symlink_to(victim.name)
                    else:
                        target.write_bytes(original)
                    ui.send(ENTER)
                ui.finish(1)
            require(victim.read_bytes() == original, f"{target.name}: original bytes changed")
            if symlink:
                require(target.is_symlink() and os.readlink(target) == victim.name,
                        f"{target.name}: destination symlink changed")
    print("PASS regular files and symlinks are refused before selection and at publication")


def cancel_and_navigate(command, work, env):
    for name, keys in (("escape", ESCAPE), ("quit", b"q"), ("interrupt", b"\x03"), ("eof", b"\x04")):
        target = work / f"{name}.nith"
        with choose(command, work, env, target) as ui:
            ui.frame(MENU, 1)
            ui.send(keys)
            ui.finish(3)
        absent(target)

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        target = work / (sig.name + ".nith")
        with choose(command, work, env, target) as ui:
            ui.frame(MENU, 1)
            ui.send(ENTER)
            ui.frame(CONFIRM, 1)
            ui.process.send_signal(sig)
            ui.finish(3)
        absent(target)

    target = work / "navigation.nith"
    with choose(command, work, env, target) as ui:
        ui.frame(MENU, 1)
        for keys, selected in ((b"\x1b[B", 2), (b"\x1b[A", 1), (b"j", 2), (b"k", 1)):
            ui.send(keys)
            ui.frame(MENU, selected)
        ui.send(b"L")
        large = ui.frame(RU_MENU, 1)
        termios.tcsetwinsize(ui.slave, (16, 64))
        small = ui.frame(RU_MENU, 1)
        require(small != large, "resize did not change the layout")
        ui.send(ENTER)
        ui.frame(RU_CONFIRM, 1)
        ui.send(ESCAPE)
        ui.frame(RU_MENU, 1)
        absent(target)
        ui.send(b"L")
        ui.frame(MENU, 1)
        ui.send(ESCAPE)
        ui.finish(3)
    absent(target)
    print("PASS cancellation keys, INT, TERM, HUP, navigation, resize, locale and termios restoration")


def prevent_accidental_save(command, work, env):
    target = work / "repeated-enter.nith"
    with choose(command, work, env, target) as ui:
        ui.frame(MENU, 1)
        ui.send(ENTER + ENTER)
        ui.frame(CONFIRM, 1)
        ui.send(ESCAPE)
        ui.frame(MENU, 1)
        ui.send(b"q")
        ui.finish(3)
    absent(target)

    target = work / "paste.nith"
    with choose(command, work, env, target) as ui:
        ui.frame(MENU, 1)
        ui.send(b"\x1b[200~4\r\r\x1b[201~")
        ui.send(ENTER)
        ui.frame(CONFIRM, 1)
        ui.send(b"\x1b[200~\r\r\x1b[201~")
        ui.send(b"q")
        ui.finish(3)
    absent(target)
    print("PASS repeated Enter and bracketed paste cannot save accidentally")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("program", type=Path)
    args = parser.parse_args()
    command = [sys.executable, "-I", str(args.program.resolve(strict=True))]
    with tempfile.TemporaryDirectory(prefix="nith-source-choose-") as directory:
        work = Path(directory)
        empty_path, cache = work / "empty-path", work / "cache"
        empty_path.mkdir()
        cache.mkdir(mode=0o700)
        env = {"PATH": str(empty_path), "HOME": str(work), "TMPDIR": str(work),
               "TERM": "xterm", "LC_ALL": "C.UTF-8"}
        publish_all(command, work, env, cache)
        refuse_collisions(command, work, env)
        cancel_and_navigate(command, work, env)
        prevent_accidental_save(command, work, env)


if __name__ == "__main__":
    try:
        main()
    except (AssertionError, OSError, sp.TimeoutExpired) as error:
        sys.exit(f"source chooser PTY: {error}")
