"""Isolation policy and plan validation with no host cgroup operations."""
import json
import os
from pathlib import Path
import resource
import subprocess as sp
import sys
import tempfile
import time

repo = Path(__file__).resolve().parents[1]
ninit, nith, ctl = (repo / "build" / cmd for cmd in ("ninit", "nith", "ninitctl"))


def run(*args, expected=0, **kwargs):
    proc = sp.run(args, text=True, capture_output=True, timeout=8, **kwargs)
    assert proc.returncode == expected, (args, proc)
    return proc.stderr if expected else proc.stdout


def probe():
    assert resource.getrlimit(resource.RLIMIT_CORE) == (0, 0)
    assert "NoNewPrivs:\t1\n" in Path("/proc/self/status").read_text()
    assert os.getenv("EXAMPLE") == "1"
    with Path("events").open("a") as out:
        print(sys.argv[1], file=out)


def test(root):
    source, db, sock = root / "entry.nith", root / "db", root / "ctl"

    def argv(name):
        return json.dumps([os.readlink("/proc/self/exe"), "-S", str(Path(__file__).resolve()), name])

    text = f"""
    service task {{
        type = oneshot exec = {argv('up')} stop_exec = {argv('down')}
        env = ["EXAMPLE=1"] cwd = "{root}" isolation = basic
    }}
    target boot {{ requires = [task] }}
    """
    source.write_text(text)
    run(nith, "compile", source, db)
    run(ninit, "--check", db)
    plan = db / "plan"
    data = plan.read_text()
    assert data.startswith("ninit-4\n")
    rows = {line.split("\0")[0]: line for line in data.splitlines()[1:]}
    assert rows["boot"].split("\0")[18:22] == ["", "0", "0", ""]
    assert rows["task"].split("\0")[18:23] == ["EXAMPLE=1", "basic", "0", "0", ""]

    def malformed(row, changes):
        fields = rows[row].split("\0")
        for index, value in changes.items():
            fields[index] = value
        modified = "\0".join(fields)
        plan.write_text(data.replace(rows[row] + "\n", modified + "\n"))
        run(ninit, "--check", db, expected=1)

    for index, value in [(19, "other"), (19, ""), (20, "101"), (20, "00"), (20, "-1"),
                         (20, "999999999999999999999"), (21, "4097"), (21, "9223372036854775808"),
                         (21, "0MiB"), (21, "04096"), (22, "../invalid"), (23, "relative"),
                         (17, "1234"), (22, "\0/bin/stray")]:
        malformed("task", {index: value})
    malformed("boot", {18: "basic"})
    malformed("boot", {20: "65536"})
    plan.write_text(data)
    if os.getenv("ENGINE"):
        sp.run([sys.executable, repo / "ninit/verify.py", os.environ["ENGINE"], plan],
               check=True, timeout=130)
    for i, setting in enumerate(("isolation=basic", "cpu_percent=50", "memory_max=64KiB")):
        bad = root / f"dinit{i}"
        source.write_text(text.replace("isolation = basic", setting))
        assert "isolation" in run(nith, "dinit", source, bad, expected=1)
        assert not bad.exists()

    limited = text.replace("isolation = basic", "isolation = private_net cpu_percent = 15 memory_max = 16MiB")
    source.write_text(limited)
    limited_db = root / "ninit-work"
    run(nith, "compile", source, limited_db)
    run(ninit, "--check", limited_db)
    limited_plan = (limited_db / "plan").read_text()
    assert "private_net\0" + "15\0" + "16777216\0\0" in limited_plan
    # Fail before binding a socket or spawning the boot task, even as root.
    reason = "cgroup limits require PID 1"
    assert reason in run(ninit, "--test-manager", limited_db, sock, expected=1)
    assert not sock.exists()
    state = root / "state"
    run(nith, "init-state", source, state)
    pending = state / ".activating"
    pending.symlink_to("generations/1")
    assert reason in run(ninit, "--sandbox-manager", state, expected=1)
    assert pending.is_symlink()
    assert not (state / "ctl").exists()
    if os.geteuid() != 0:
        assert reason in run(ninit, "--user", "work", expected=1,
                             env={**os.environ, "XDG_RUNTIME_DIR": str(root)})
        assert not (limited_db / "ctl").exists()
    assert not (root / "events").exists()

    previous = root / "old.nith"
    previous.write_text("target boot {}")
    active = root / "active"
    run(nith, "init-state", previous, active)
    sandbox = sp.Popen([ninit, "--sandbox-manager", active])
    try:
        until = time.monotonic() + 5
        while not (active / "ctl").is_socket():
            assert sandbox.poll() is None and time.monotonic() < until
            time.sleep(0.01)
        before = run(ctl, "-p", active / "ctl", "snapshot")
        assert reason in run(nith, "apply", "--state", active, source, expected=1)
        assert before == run(ctl, "-p", active / "ctl", "snapshot")
        assert [p.name for p in (active / "generations").iterdir()] == ["1"]
        assert sorted(p.name for p in active.iterdir()) == ["ctl", "current", "generations"]
        run(ctl, "-p", active / "ctl", "poweroff")
        assert sandbox.wait(timeout=5) == 0
    finally:
        if sandbox.poll() is None:
            sandbox.terminate()
            sandbox.wait(timeout=5)

    source.write_text(text)

    def call(*args, expected=0):
        return run(ctl, "-p", sock, *args, expected=expected)

    manager = sp.Popen([ninit, "--test-manager", db, sock])
    try:
        until = time.monotonic() + 5
        while not sock.is_socket():
            assert manager.poll() is None and time.monotonic() < until
            time.sleep(0.01)
        call("start", "boot")
        assert (root / "events").read_text() == "up\n"
        assert call("snapshot", "full").endswith(data)
        assert len(run(nith, "plan", "--socket", sock, source).splitlines()) == 1
        plan.write_text(limited_plan)
        assert reason in call("rescan", expected=1)
        plan.write_text(data.replace("basic", "private_net"))
        assert "execution context" in call("rescan", expected=1)
        assert call("snapshot", "full").endswith(data)
        plan.write_text(data)
        call("stop", "task")
        assert (root / "events").read_text() == "up\ndown\n"
        call("poweroff")
        assert manager.wait(timeout=5) == 0
    finally:
        if manager.poll() is None:
            manager.terminate()
            manager.wait(timeout=5)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        probe()
    else:
        with tempfile.TemporaryDirectory() as temp:
            test(Path(temp))
        print("Isolation profiles, v4 snapshots and PID 1-only cgroup checks passed")
