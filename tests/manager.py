"""Run a synthetic service tree as an ordinary process on a private socket."""
from pathlib import Path
import subprocess as sp
import tempfile
import time

bin_dir = Path(__file__).resolve().parents[1] / "build"
manager = bin_dir / "ninit"
ctl = bin_dir / "ninitctl"


def job(name, rank, kind, deps, *argv):
    return "\0".join([name, str(rank), kind, "0", "/", "", "3000", deps, "2000",
                      str(len(argv)), "0", *argv]) + "\n"


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    socket = root / "ctl"
    data = root / "plan"
    dispatch = root / "dispatch"
    dispatch.write_bytes(b"00001202")
    worker = job("worker", 1, "process", "", "sleep", "30")
    boot = job("boot", 2, "internal", "+worker")
    check = [manager, "--check", root]
    for broken in (boot, worker + worker + boot, worker + boot.replace("+worker", "+missing"),
                   worker + job("boot", 1, "internal", "+worker")):
        data.write_text("ninit-1\n" + broken)
        assert sp.run(check, capture_output=True).returncode == 1
    data.write_text("ninit-1\n" + worker + boot)
    sp.run(check, check=True)

    def call(*args, expected=0):
        proc = sp.run([ctl, "-p", socket, *args], capture_output=True, text=True, timeout=5)
        assert proc.returncode == expected, (args, proc)
        return proc.stdout

    proc = sp.Popen([manager, "--test-manager", root, socket])
    try:
        until = time.monotonic() + 5
        while not socket.exists():
            if proc.poll() is not None or time.monotonic() > until:
                raise RuntimeError("manager failed to start")
            time.sleep(0.01)
        assert "worker" in call("list")
        assert "State: started" in call("status", "worker")
        call("restart", "worker")
        call("stop", "worker")
        assert "State: stopped" in call("status", "worker")
        call("start", "worker")
        call("rescan")
        call("status", "missing", expected=1)
        call("poweroff")
        assert proc.wait(timeout=5) == 0
        assert not socket.exists()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
print("Plan checks and isolated manager lifecycle passed")
