"""Transactional switching, interrupted clients and recovery on private sockets."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import time

b = Path(__file__).resolve().parents[1] / "build"
nith, ninit, ctl, fault = (b / name for name in ("nith", "ninit", "ninitctl", "nith-interrupt"))
sleep, sh = map(json.dumps, (shutil.which("sleep"), shutil.which("sh")))
base = f"""
service anchor {{ exec = [{sleep}, "200"] }}
service worker {{ exec = [{sleep}, "201"] }}
target boot {{ requires = [anchor, worker] }}
"""
change = base.replace('"201"', '"202"')


def run(*args, expected=0, crash=None):
    env = os.environ.copy()
    if crash:
        env["NITH_INTERRUPT"] = crash
    p = sp.run(args, text=True, capture_output=True, timeout=12, env=env)
    assert p.returncode == expected, (args, crash, p)
    return p.stderr if expected else p.stdout


def wait_for(predicate, manager):
    until = time.monotonic() + 6
    while not predicate():
        assert manager.poll() is None and time.monotonic() < until
        time.sleep(0.01)


class Sandbox:
    def __init__(self, work):
        self.root = work / "state"
        self.socket = self.root / "ctl"
        self.a, self.b = work / "a.nith", work / "b.nith"
        self.a.write_text(base)
        self.b.write_text(change)
        run(nith, "init-state", self.a, self.root)

    def cli(self, op, *args, **kwargs):
        bin = fault if kwargs.get("crash") else nith
        return run(bin, op, "--state", self.root, *args, **kwargs)

    def control(self, *args):
        return run(ctl, "-p", self.socket, *args)

    def plan(self, file):
        head, *steps = run(nith, "plan", "--socket", self.socket, file).splitlines()
        return head.split()[1], steps

    def pid(self, name):
        row, = (r for r in self.control("snapshot").splitlines() if r.startswith(name + "\t"))
        return int(row.split("\t")[2])

    def active(self):
        return os.readlink(self.root / "current")

    def healthy(self, file):
        assert self.pid("anchor") == self.anchor
        assert self.pid("worker") > 1
        assert not self.plan(file)[1]
        assert not (self.root / "transaction").exists()


@contextmanager
def manager(work):
    s = Sandbox(work)
    m = sp.Popen([ninit, "--sandbox-manager", s.root])
    try:
        wait_for(s.socket.is_socket, m)
        s.anchor = s.pid("anchor")
        assert s.anchor > 1
        yield s, m
        s.control("poweroff")
        assert m.wait(timeout=5) == 0
    finally:
        if m.poll() is None:
            m.terminate()
            m.wait(timeout=5)


def interruptions(work):
    with manager(work) as (s, _):
        rev, steps = s.plan(s.b)
        assert steps == ["stop boot", "stop worker", "rescan", "start worker", "start boot"]
        points = ["begin:0", f"commit:{len(steps)}"]
        for n in range(1, len(steps) + 1):
            points.extend([f"before:{n}", f"after:{n}"])
        for point in points:
            s.cli("apply", s.b, crash=point, expected=86)
            assert (s.root / "transaction").is_file()
            assert "unfinished" in s.cli("apply", s.b, expected=1)
            assert "unfinished" in s.cli("rollback", expected=1)
            s.cli("recover")
            assert "no pending" in s.cli("recover")
            assert s.active() == "generations/1"
            s.healthy(s.a)
        # Repeated interruptions during recovery use fresh observations.
        s.cli("apply", s.b, crash="after:4", expected=86)
        s.cli("recover", crash="after:1", expected=86)
        s.cli("recover")
        s.healthy(s.a)
        # The production binary ignores the test hook entirely.
        run(nith, "apply", "--state", s.root, s.b, crash="after:1")
        s.healthy(s.b)
        unchanged = s.pid("worker")
        assert "unchanged" in s.cli("apply", s.b)
        assert s.pid("worker") == unchanged
        s.cli("rollback")
        s.healthy(s.a)


def validate(work):
    with manager(work) as (s, m):
        first, _ = s.plan(s.b)
        s.control("stop", "worker")
        assert "stale" in s.cli("apply", "--if-revision", first, s.b, expected=1)
        assert sorted((s.root / "generations").iterdir()) == [s.root / "generations/1"]
        assert s.pid("worker") == 0
        s.control("hold", "worker", "10s")
        assert "unchanged" in s.cli("apply", s.a)
        assert s.pid("worker") == 0
        s.control("release", "worker")
        s.cli("apply", s.a)
        s.healthy(s.a)
        assert s.active() == "generations/1"
        assert not (s.root / "last").exists()
        # A foreign --test-manager using the expected socket is insufficient.
        fake = work / "other"
        run(nith, "init-state", s.a, fake)
        other = sp.Popen([ninit, "--test-manager", fake / "current", fake / "ctl"])
        try:
            wait_for((fake / "ctl").is_socket, other)
            assert "expected sandbox" in run(nith, "apply", "--state", fake, s.b, expected=1)
            run(ctl, "-p", fake / "ctl", "poweroff")
            assert other.wait(timeout=5) == 0
        finally:
            if other.poll() is None:
                other.terminate()
                other.wait(timeout=5)
        # The controller lock is distinct from the manager lifetime lock.
        lock = os.open(s.root, os.O_RDONLY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            assert "another Nith" in s.cli("apply", s.b, expected=1)
        finally:
            os.close(lock)
        flag = work / "inside"
        gate = work / "go"
        release = f"echo ok > {flag}; while ! test -f {gate}; do {shutil.which('sleep')} 0.02; done"
        script = f'service slow {{ type = oneshot exec = [{sh}, "-c", "{release}"] }}\n'
        s.b.write_text(script + change.replace("anchor, worker", "anchor, worker, slow"))
        token = s.plan(s.b)[0]
        request = [nith, "apply", "--state", s.root, "--if-revision", token, s.b]
        client = sp.Popen(request, stdout=sp.PIPE, stderr=sp.PIPE)
        try:
            wait_for(flag.exists, m)
            assert "another Nith" in run(*request, expected=1)
        finally:
            gate.touch()
            out = client.communicate(timeout=10)
        assert client.returncode == 0, out
        assert "stale" in run(*request, expected=1)
        s.healthy(s.b)
        s.cli("rollback")
        s.healthy(s.a)


def failures(work):
    with manager(work) as (s, _):
        # Manager rejects the attempted publication after stopping both
        # changed jobs. No temporary file belonging to the caller is removed.
        busy = s.root / ".activating"
        busy.write_text("occupied")
        error = s.cli("apply", s.b, expected=1)
        assert "restored generation 1" in error and "rescan" in error
        assert busy.read_text() == "occupied"
        busy.unlink()
        s.healthy(s.a)
        # A failed required oneshot has a real, non-reversible side effect.
        marker = work / "external"
        bad = f'service broken {{ type = oneshot exec = [{sh}, "-c", "echo once >> {marker}; exit 7"] }}\n'
        s.b.write_text(bad + change.replace("anchor, worker", "anchor, worker, broken"))
        error = s.cli("apply", s.b, expected=1)
        assert "external effects" in error and "start broken" in error, error
        assert marker.read_text() == "once\n"
        trace = (s.root / "failed").read_text()
        assert "start broken\n" in trace and "restore\t1" in trace
        s.healthy(s.a)
        # An optional oneshot can fail. The parent must not run it twice.
        s.b.write_text(bad + base.replace("target boot {", "target boot { wants = [broken]"))
        s.cli("apply", s.b)
        assert marker.read_text() == "once\nonce\n"
        assert "State: started" in s.control("status", "boot")
        assert "optional-failure\tbroken" in (s.root / "last").read_text()
        s.cli("rollback")
        s.healthy(s.a)
        # A broken old generation must not be silently accepted by recover.
        s.b.write_text(change)
        s.cli("apply", s.b, crash="after:3", expected=86)
        old = s.root / "generations/1/plan"
        original = old.read_bytes()
        old.write_text("unreadable plan\n")
        assert "canonical" in s.cli("recover", expected=1)
        assert (s.root / "transaction").is_file()
        old.write_bytes(original)
        s.cli("recover")
        s.healthy(s.a)


for case in interruptions, validate, failures:
    with tempfile.TemporaryDirectory() as temp:
        case(Path(temp))
print("Interrupted apply/recovery, holds, drift, clients, failed publication and rollback passed")
