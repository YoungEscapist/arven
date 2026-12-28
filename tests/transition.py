"""Rehearse Nith transitions on a private socket with real child processes."""
from pathlib import Path
import json
import shutil
import subprocess as sp
import tempfile
import time

bin_dir = Path(__file__).resolve().parents[1] / "build"
nith = bin_dir / "nith"
sleep = json.dumps(shutil.which("sleep"))
assert sleep != "null"


def source(version):
    return f"""
    service stable {{ exec = [{sleep}, "70"] wants = [db] }}
    service db {{ exec = [{sleep}, "{version}"] }}
    service web {{ exec = [{sleep}, "71"] requires = [db] }}
    target boot {{ requires = [web, stable] after = [idle] }}
    target idle {{}}
    """


def run(*args):
    return sp.check_output(args, timeout=5, text=True)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    socket = root / "ctl"
    live = root / "current"
    a, b, c = (root / f"{name}.nith" for name in "abc")
    a.write_text(source(60))
    b.write_text(source(61))
    c.write_text(source(61).replace("web", "app"))
    for src in (a, b, c):
        run(nith, "compile", src, root / src.stem)
    live.symlink_to(a.stem)

    def call(*args):
        return run(bin_dir / "ninitctl", "-p", socket, *args)

    def children(version):
        # A non-notifying service can be marked up before /proc shows exec.
        path = Path(f"/proc/{manager.pid}/task/{manager.pid}/children")
        until = time.monotonic() + 5
        while time.monotonic() < until:
            seen = {}
            for pid in path.read_text().split():
                try:
                    argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
                except FileNotFoundError:
                    break
                if len(argv) == 3:
                    seen[argv[1]] = pid
            if set(seen) == {b"70", b"71", version}:
                return seen
            time.sleep(0.01)
        raise AssertionError(f"unexpected children: {seen}")

    def transition(old, new):
        steps = run(nith, "plan", old, new).splitlines()
        for step in steps:
            if step == "rescan":
                staged = root / "next"
                staged.symlink_to(new.stem)
                staged.replace(live)
            call(*step.split())
        assert "State: started" in call("status", "boot")
        assert "State: stopped" in call("status", "idle")
        return steps

    manager = sp.Popen([bin_dir / "ninit", "--test-manager", live, socket])
    try:
        until = time.monotonic() + 5
        while not socket.exists():
            if manager.poll() is not None or time.monotonic() > until:
                raise RuntimeError("test manager failed to start")
            time.sleep(0.01)
        assert "State: started" in call("status", "boot")
        before = children(b"60")
        assert transition(a, b) == ["stop boot", "stop web", "stop db", "rescan",
                                    "start db", "start web", "start boot"]
        after = children(b"61")
        assert before[b"70"] == after[b"70"] and before[b"71"] != after[b"71"]
        assert b"61" in after and b"60" not in after
        assert transition(b, b) == [] and after == children(b"61")
        assert transition(b, c) == ["stop boot", "stop web", "rescan", "start app", "start boot"]
        assert "State: started" in call("status", "app")
        transition(c, a)
        assert "State: started" in call("status", "web")
        assert children(b"60")[b"70"] == before[b"70"]
        call("poweroff")
        assert manager.wait(timeout=5) == 0
    finally:
        if manager.poll() is None:
            manager.terminate()
            manager.wait(timeout=5)
print("A -> B -> B -> C -> A passed, unaffected PID preserved")
