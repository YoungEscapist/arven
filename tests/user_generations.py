"""Transactional Nith changes in named, unprivileged user sessions."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time

build = Path(os.environ.get("NINIT_TEST_BUILD", Path(__file__).resolve().parents[1] / "build")).absolute()
nith, manager, ctl = (build / binary for binary in ("nith", "ninit", "ninitctl"))


def run(env, *args, error=None):
    p = sp.run(args, env=env, stdin=sp.DEVNULL, text=True, capture_output=True, timeout=12)
    assert p.returncode == int(error is not None), (args, p)
    if error is not None:
        assert p.stderr and error in p.stderr, (args, error, p)
    return p.stdout


class Session:
    def __init__(self, runtime, name):
        self.name = name
        self.env = {"XDG_RUNTIME_DIR": str(runtime), "HOME": str(runtime), "PATH": ""}
        self.root = runtime / f"ninit-{name}"
        self.socket = self.root / "ctl"
        self.base = runtime / f"{name}.nith"
        self.new = runtime / f"{name}-new.nith"
        # A failed test also removes this file, allowing any orphaned worker
        # to exit even if its manager had to be killed during cleanup.
        worker = runtime / f"{name}.py"
        worker.write_text("import os, time\nwhile os.path.isfile(__file__): time.sleep(0.1)\n")
        command = json.dumps([sys.executable, "-IS", str(worker)])
        base = f"service worker {{ exec = {command} }}\ntarget boot {{ requires = [worker] }}\n"
        extra = f'service report {{ type = oneshot exec = [{json.dumps(shutil.which("true"))}] }}\n'
        self.base.write_text(base)
        self.new.write_text(extra + base.replace("[worker]", "[worker, report]"))
        run(self.env, nith, "init-state", self.base, self.root)
        st = self.root.stat()
        self.scope = f"user@{name}:{st.st_dev:x}.{st.st_ino:x}"

    def control(self, *args, **kwargs):
        return run(self.env, ctl, "--user", self.name, *args, **kwargs)

    def cli(self, op, *args, **kwargs):
        return run(self.env, nith, op, "--state", self.root, *args, **kwargs)

    def snapshot(self):
        head, *jobs = self.control("snapshot").splitlines()
        version, token, scope, count = head.split("\t")
        assert version == "ninit-snapshot-1" and scope == self.scope, head
        assert int(count) == len(jobs)
        return token, {row[0]: row[1:] for row in (line.split("\t") for line in jobs)}

    def worker(self, generation):
        token, jobs = self.snapshot()
        expected = {"worker", "boot"} if generation == 1 else {"worker", "boot", "report"}
        assert set(jobs) == expected and all(row[0] == "up" for row in jobs.values()), jobs
        pid = int(jobs["worker"][1])
        assert pid > 1 and Path(f"/proc/{pid}").stat().st_uid == os.getuid()
        assert os.readlink(self.root / "current") == f"generations/{generation}"
        assert not (self.root / "transaction").exists()
        return token, pid

    @contextmanager
    def running(self, *, deferred=False):
        args = [manager, "--user", self.name, "--generations"]
        if deferred:
            args.append("--defer-boot")
        p = sp.Popen(args, env=self.env, stdin=sp.DEVNULL)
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
            while not deferred and self.snapshot()[1]["boot"][0] != "up":
                assert p.poll() is None and time.monotonic() < until, self.snapshot()
                time.sleep(0.01)
            yield p
            self.control("shutdown")
            assert p.wait(timeout=6) == 0 and not self.socket.exists()
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=6)
                except sp.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=5)


def wrong_session(left, right):
    before = left.snapshot(), right.snapshot()
    # Both sockets are real and private. The identity of the state directory
    # must still match, including when both runtime directories use one name.
    saved = left.root / "saved"
    left.socket.rename(saved)
    try:
        right.socket.rename(left.socket)
        try:
            left.control("stop", "worker", error="wrong user session")
            left.cli("apply", left.new, error="wrong user session")
        finally:
            left.socket.rename(right.socket)
    finally:
        saved.rename(left.socket)
    assert (left.snapshot(), right.snapshot()) == before
    for session in (left, right):
        assert not (session.root / "transaction").exists()
        assert [p.name for p in (session.root / "generations").iterdir()] == ["1"]


def exercise(runtime):
    foreign = runtime / "other"
    foreign.mkdir(mode=0o700)
    a, b = Session(runtime, "work"), Session(runtime, "music")
    run(a.env, manager, "--user", a.name, error="--generations")
    fixed = runtime / "ninit-fixed"
    run(a.env, nith, "compile", a.base, fixed)
    run(a.env, manager, "--user", "fixed", "--generations", error="init-state")
    with b.running():
        sibling = b.worker(1)
        with a.running():
            old, pid = a.worker(1)
            assert pid != sibling[1]
            run(a.env, manager, "--user", a.name, "--generations", error="already running")
            a.control("poweroff", error="shutdown only")
            a.control("rescan", error="nith apply")
            wrong_session(a, b)
            same_name = Session(foreign, "work")
            with same_name.running():
                wrong_session(a, same_name)
                run(same_name.env, nith, "apply", "--state", a.root, a.new, error="wrong user session")
                assert a.worker(1) == (old, pid)
                same_name.worker(1)
            preview = run(a.env, nith, "plan", "--socket", a.socket, a.new).splitlines()
            assert preview[0] == f"revision {old} {a.scope}" and "start report" in preview
            assert "stop worker" not in preview and a.worker(1) == (old, pid)
            a.cli("apply", "--if-revision", old, a.new)
            changed, current = a.worker(2)
            assert current == pid and changed != old
            a.cli("apply", "--if-revision", old, a.base, error="stale revision")
            assert a.worker(2) == (changed, pid) and b.worker(1) == sibling
            assert not (a.root / "generations/3").exists()
        assert not Path(f"/proc/{pid}").exists() and b.worker(1) == sibling
        with a.running():
            fresh, new_pid = a.worker(2)
            assert fresh != changed and new_pid != pid
            a.cli("apply", "--if-revision", changed, a.base, error="stale revision")
            assert "unchanged" in a.cli("apply", a.new)
            a.cli("rollback")
            assert a.worker(1)[1] == new_pid and b.worker(1) == sibling
            assert "no pending" in a.cli("recover")
        assert not Path(f"/proc/{new_pid}").exists() and b.worker(1) == sibling
    assert not Path(f"/proc/{sibling[1]}").exists()


def deferred_boot(runtime):
    a = Session(runtime, "deferred")
    with a.running(deferred=True):
        jobs = a.snapshot()[1]
        assert all(row[0] == "down" for row in jobs.values()), jobs
        assert jobs["boot"][6] == "down"
        a.control("hold", "boot", "10s")
        a.control("start", "boot", error="held down")
        a.control("release", "boot")
        assert a.snapshot()[1]["boot"][6] == "down"
        a.control("start", "boot")
        a.worker(1)
        assert a.snapshot()[1]["boot"][6] == "-"
        plan = run(a.env, nith, "plan", "--socket", a.socket, a.new).splitlines()[1:]
        step = plan.index("rescan") + 1
        pending = sp.run([build / "nith-interrupt", "apply", "--state", a.root, a.new],
                         env={**a.env, "NITH_INTERRUPT": f"after:{step}"},
                         stdin=sp.DEVNULL, capture_output=True, timeout=8)
        assert pending.returncode == 86, pending
    with a.running(deferred=True):
        assert os.readlink(a.root / "current") == "generations/2"
        jobs = a.snapshot()[1]
        assert "report" in jobs and all(row[0] == "down" for row in jobs.values()), jobs
        a.cli("recover")
        # No worker or oneshot may run while the package coordinator is
        # still validating the restored selection on a fresh manager.
        assert os.readlink(a.root / "current") == "generations/1"
        token, restored = a.snapshot()
        assert all(row[0] == "down" and row[1] == "0" for row in restored.values()), restored
        assert restored["boot"][6] == "down"
        assert not (a.root / "transaction").exists()
        plan = run(a.env, nith, "plan", "--socket", a.socket, a.new).splitlines()[1:]
        assert plan == ["rescan"], plan
        a.control("start", "boot")
        fresh, _ = a.worker(1)
        assert fresh != token
        assert a.snapshot()[1]["boot"][6] == "-"
        a.cli("apply", a.new)
        a.worker(3)


def interrupted(runtime):
    a = Session(runtime, "repair")
    manager_args = [manager, "--user", a.name, "--generations"]
    original = a.root / "current/plan"
    original.chmod(0o620)
    run(a.env, *manager_args, error="invalid generation")
    original.chmod(0o600)
    os.link(original, runtime / "second-link")
    run(a.env, *manager_args, error="invalid generation")
    (runtime / "second-link").unlink()
    with a.running():
        _, anchor = a.worker(1)
        limited = runtime / "limited.nith"
        limited.write_text(a.base.read_text().replace("exec =", "cpu_percent=50 exec ="))
        a.cli("apply", limited, error="PID 1")
        assert a.worker(1)[1] == anchor
        assert not (a.root / "generations/2").exists()
        # Terminate the transaction client after activation, before it
        # records success. A pending journal must be recovered first.
        plan = run(a.env, nith, "plan", "--socket", a.socket, a.new).splitlines()[1:]
        step = plan.index("rescan") + 1
        proc = sp.run([build / "nith-interrupt", "apply", "--state", a.root, a.new],
                      env={**a.env, "NITH_INTERRUPT": f"after:{step}"},
                      stdin=sp.DEVNULL, capture_output=True, timeout=8)
        assert proc.returncode == 86, proc
        assert os.readlink(a.root / "current") == "generations/2"
        a.cli("apply", a.base, error="unfinished transaction")
        a.cli("recover")
        assert a.worker(1)[1] == anchor
        assert (a.root / "failed").is_file()


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        run({}, manager, "--user", "work", "--generations", error="non-root")
        print("Root rejected. Run as an ordinary account for user generation coverage.")
    else:
        os.umask(0o077)
        with tempfile.TemporaryDirectory() as work:
            exercise(Path(work).resolve())
            interrupted(Path(work).resolve())
            deferred_boot(Path(work).resolve())
        print("PASS named user generations, private scopes, worker retention, reopen, recovery and rollback")
