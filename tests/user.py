"""Named, unprivileged user managers, sharing neither services nor control sockets."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess as sp
import tempfile
import time

build = Path(__file__).resolve().parents[1] / "build"
nith, manager, ctl = (build / binary for binary in ("nith", "ninit", "ninitctl"))
sleep = json.dumps(shutil.which("sleep"))
source = f'service worker {{ exec = [{sleep}, "90"] }}\ntarget boot {{ requires = [worker] }}\n'


def run(env, *args, error=None):
    p = sp.run(args, env=env, text=True, capture_output=True, timeout=6)
    assert p.returncode == int(error is not None), (args, p)
    if error is not None:
        assert error in p.stderr, (args, error, p)
    return p.stdout


class Session:
    def __init__(self, runtime, name, text=source):
        self.name = name
        self.env = {"XDG_RUNTIME_DIR": str(runtime), "PATH": "", "HOME": str(runtime),
                    "NINIT_TEST_SECRET": "not-for-worker", "SSH_AUTH_SOCK": "/test"}
        self.root = runtime / f"ninit-{name}"
        self.socket = self.root / "ctl"
        self.entry = runtime / f"{name}.nith"
        self.entry.write_text(text)
        run(self.env, nith, "compile", self.entry, self.root)

    def call(self, *args, error=None):
        return run(self.env, ctl, "--user", self.name, *args, error=error)

    def snapshot(self):
        head, *jobs = self.call("snapshot").splitlines()
        version, token, scope, count = head.split("\t")
        assert version == "ninit-snapshot-1" and scope == "user@" + self.name
        assert int(count) == len(jobs)
        return token, {row[0]: row[1:] for row in (line.split("\t") for line in jobs)}

    def worker(self):
        token, jobs = self.snapshot()
        assert jobs["worker"][0] == jobs["boot"][0] == "up"
        pid = int(jobs["worker"][1])
        assert pid > 1
        return token, pid

    @contextmanager
    def running(self):
        p = sp.Popen([manager, "--user", self.name], env=self.env)
        try:
            until = time.monotonic() + 6
            while True:
                assert p.poll() is None and time.monotonic() < until, self.name
                if self.socket.is_socket() and self.socket.stat().st_mode & 0o777 == 0o600:
                    with socket.socket(socket.AF_UNIX) as probe:
                        probe.settimeout(1)
                        if probe.connect_ex(str(self.socket)) == 0:
                            break
                time.sleep(0.01)
            assert self.socket.stat().st_mode & 0o777 == 0o600
            yield p
        finally:
            if p.poll() is None:
                p.terminate()
            p.wait(timeout=6)


def lifecycle(runtime):
    a, b = Session(runtime, "A.1"), Session(runtime, "B-2")
    # Calling the client by basename, with no command, cannot start a server.
    run(a.env, ctl, "--user", a.name, error="usage: ninitctl")
    assert not a.socket.exists()
    with a.running() as left, b.running() as right:
        rev, pid = a.worker()
        sibling = b.worker()
        assert pid != sibling[1]
        assert Path(f"/proc/{pid}/status").stat().st_uid == os.getuid()
        env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        assert b"PATH=" in env and f"HOME={runtime}".encode() in env
        assert not any(key.startswith((b"NINIT_TEST_SECRET=", b"SSH_AUTH_SOCK=")) for key in env)
        run(a.env, manager, "--user", a.name, error="already running")
        a.call(error="usage: ninitctl")
        a.call("-p", b.socket, "shutdown", error="choose one")
        a.call("--user", b.name, "shutdown", error="choose one")
        run(a.env, ctl, "-p", b.socket, "--user", a.name, "shutdown", error="choose one")
        for op in ("halt", "reboot", "poweroff"):
            a.call(op, error="shutdown only")
        a.call("rescan", error="restart the user manager")
        for sig in (signal.SIGHUP, signal.SIGUSR1, signal.SIGUSR2):
            left.send_signal(sig)
            assert a.worker() == (rev, pid)
        preview = run(a.env, nith, "plan", "--socket", a.socket, a.entry)
        assert preview == f"revision {rev} user@{a.name}\n"
        run(a.env, nith, "apply", "--state", a.root, a.entry, error="another Nith transaction")
        a.call("--if-revision", rev, "stop", "worker")
        assert "State: stopped" in a.call("status", "boot")
        a.call("--if-revision", rev, "start", "boot", error="stale revision")
        a.call("hold", "worker", "5s")
        a.call("start", "worker", error="held down")
        a.call("release", "worker")
        a.call("start", "boot")
        assert not Path(f"/proc/{pid}").exists()
        current = a.worker()[1]
        a.call("restart", "worker")
        assert "State: started" in a.call("status", "worker")
        assert not Path(f"/proc/{current}").exists()
        assert b.worker() == sibling

        # A valid, moved user socket does not turn a sandbox root into a user
        # manager. Exercise the scope check, independently of the session lock.
        other = runtime / "sandbox"
        run(a.env, nith, "init-state", a.entry, other)
        a.socket.rename(other / "ctl")
        try:
            run(a.env, nith, "apply", "--state", other, a.entry, error="expected sandbox manager")
            assert not (other / "transaction").exists()
        finally:
            (other / "ctl").rename(a.socket)
        before = a.snapshot()
        a.socket.rename(runtime / "saved")
        b.socket.rename(a.socket)
        try:
            a.call("shutdown", error="wrong user session")
        finally:
            a.socket.rename(b.socket)
            (runtime / "saved").rename(a.socket)
        assert b.worker() == sibling and a.snapshot() == before

        worker = int(before[1]["worker"][1])
        a.call("shutdown")
        assert left.wait(timeout=5) == 0
        assert not a.socket.exists() and not Path(f"/proc/{worker}").exists()
        assert b.worker() == sibling
        with a.running() as fresh:
            assert a.worker()[0] != rev
            a.call("--if-revision", rev, "stop", "worker", error="stale revision")
            fresh.send_signal(signal.SIGINT)
            assert fresh.wait(timeout=5) == 0
            assert not a.socket.exists() and b.worker() == sibling
        right.terminate()
        assert right.wait(timeout=5) == 0
        assert not b.socket.exists() and not Path(f"/proc/{sibling[1]}").exists()


def matching_names(runtime):
    # A named request must never target a different directory just because
    # another session owner used the same basename.
    one, two = runtime / "one", runtime / "two"
    for root in one, two:
        root.mkdir(mode=0o700)
    a, b = (Session(root, "match", "target boot {}") for root in (one, two))
    with a.running(), b.running():
        a.socket.rename(one / "saved")
        b.socket.rename(a.socket)
        try:
            a.call("stop", "boot", error="wrong user session")
        finally:
            a.socket.rename(b.socket)
            (one / "saved").rename(a.socket)
        assert a.snapshot()[1]["boot"][0] == b.snapshot()[1]["boot"][0] == "up"


def paths(runtime):
    s = Session(runtime, "paths", "target boot {}")
    for name in ("", ".", "..", ".hidden", "../escape", "/tmp", "a/b", "a b", "a\tb",
                 "a@b", "-p", "n" * 65):
        run(s.env, manager, "--user", name, error="invalid user session")
        run(s.env, ctl, "--user", name, "shutdown", error="invalid user session")
    run({}, manager, "--user", s.name, error="missing XDG_RUNTIME_DIR")
    alias = runtime / "alias"
    alias.symlink_to(runtime)
    for path in (".", str(alias), str(s.root / "..")):
        run({"XDG_RUNTIME_DIR": path}, manager, "--user", s.name, error="absolute XDG_RUNTIME_DIR")
    for path in (runtime, s.root):
        path.chmod(0o750)
        try:
            run(s.env, manager, "--user", s.name, error="private directory")
        finally:
            path.chmod(0o700)
    (runtime / "ninit-shortcut").symlink_to(s.root)
    run(s.env, manager, "--user", "shortcut", error="private directory")
    for name in ("plan", "dispatch"):
        path, saved = s.root / name, runtime / "original"
        path.rename(saved)
        path.symlink_to(saved)
        run(s.env, manager, "--user", s.name, error=f"invalid user session {name}")
        path.unlink()
        os.link(saved, path)
        run(s.env, manager, "--user", s.name, error=f"invalid user session {name}")
        saved.unlink()
        path.chmod(0o666)
        run(s.env, manager, "--user", s.name, error=f"invalid user session {name}")
        path.chmod(0o600)
    s.socket.write_text("owner data")
    run(s.env, manager, "--user", s.name, error="private user session socket")
    assert s.socket.read_text() == "owner data"
    s.socket.unlink()
    with socket.socket(socket.AF_UNIX) as live:
        live.bind(str(s.socket))
        live.listen()
        s.socket.chmod(0o600)
        run(s.env, manager, "--user", s.name, error="already in use")
        assert s.socket.is_socket()
    # Leaving a stale socket behind is equivalent to an interrupted manager.
    with s.running() as p:
        assert s.snapshot()[1]["boot"][0] == "up"
        p.kill()   # empty boot, no children to orphan
        assert p.wait(timeout=5) == -signal.SIGKILL
    assert s.socket.is_socket()
    with s.running() as p:
        real = runtime / "saved-ctl"
        s.socket.rename(real)
        s.socket.symlink_to(real)
        s.call("shutdown", error="private user session socket")
        s.socket.unlink()
        os.link(real, s.socket)
        s.call("shutdown", error="private user session socket")
        s.socket.unlink()
        real.rename(s.socket)
        s.socket.chmod(0o666)
        s.call("shutdown", error="private user session socket")
        s.socket.chmod(0o600)
        # Replacing a directory after bind cannot make the manager remove
        # a file in its replacement on exit.
        moved = runtime / "moved"
        s.root.rename(moved)
        s.root.mkdir(mode=0o700)
        s.socket.write_text("keep")
        p.terminate()
        assert p.wait(timeout=5) == 0 and not (moved / "ctl").exists()
        assert s.socket.read_text() == "keep"


if os.getuid() == 0:
    run({}, manager, "--user", "work", error="non-root")
    print("Root rejected. Run tests/user.py as an ordinary account for session coverage.")
else:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as work:
        lifecycle(Path(work))
        paths(Path(work))
        matching_names(Path(work))
    print("Two independent user sessions, signals, restart, private paths and apply refusal passed")
