"""Check the service protocol with real processes and a private ninit socket."""
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile
import time

bin_dir = Path(__file__).resolve().parents[1] / "build"
nith = bin_dir / "nith"
ninit = bin_dir / "ninit"


def wait_for(predicate):
    end = time.monotonic() + 5
    while not predicate():
        if time.monotonic() >= end:
            raise TimeoutError("service test timed out")
        time.sleep(0.01)


def child(action, directory):
    root = Path(directory)
    if action in ("ready", "hang", "stubborn"):
        assert os.environ["UNIT_SV_READY_FD"] == "3"
        if action != "ready":
            signal.signal(signal.SIGINT, signal.SIG_IGN if action == "stubborn" else signal.SIG_DFL)
            (root / "hanging").touch()
        else:
            (root / "waiting").touch()
            wait_for((root / "release").exists)
            os.write(3, b"\n")
            os.close(3)
        time.sleep(30)
    elif action == "fail":
        sys.exit(7)
    else:
        with (root / "history").open("a") as log:
            print(action, file=log)


def check(root):
    socket = root / "ctl"
    plan = root / "plan"
    src = root / "test.nith"
    history = root / "history"

    def argv(action):
        return json.dumps([sys.executable, str(Path(__file__).resolve()), action, str(root)],
                          ensure_ascii=False)

    src.write_text(f"""
    target boot {{ requires = [prepare] }}
    service worker {{
        exec = {argv('ready')}
        readiness = fd
        start_timeout = 8s
        stop_timeout = 1500ms
    }}
    service prepare {{
        type = oneshot
        exec = {argv('up')}
        stop_exec = {argv('down')}
        requires = [worker]
        start_timeout = 4s
        stop_timeout = 3s
    }}
    service silent {{
        readiness = fd
        exec = {argv('hang')}
        start_timeout = 750ms
        stop_timeout = 1s
    }}
    service fail {{
        type = oneshot
        exec = {argv('fail')}
        stop_exec = {argv('unexpected')}
        start_timeout = 4s
    }}
    service stubborn {{
        readiness = fd
        exec = {argv('stubborn')}
        start_timeout = 500ms
        stop_timeout = 150ms
    }}
    service bad_cleanup {{
        type = oneshot
        exec = {argv('up')}
        stop_exec = {argv('fail')}
    }}
    target blocked {{ requires = [fail] }}
    """)
    sp.run([nith, "compile", src, plan], check=True, timeout=5)
    sp.run([ninit, "--check", plan], check=True, timeout=5)
    records = [line.split("\0") for line in (plan / "plan").read_text().split("\n")[1:-1]]
    fields = {record[0]: record[2:] for record in records}
    assert fields["worker"][:9] == ["process", "1", "/", "", "8000", "", "1500", "4", "0"]
    assert fields["prepare"][:9] == ["scripted", "0", "/", "", "4000", "+worker", "3000", "4", "4"]
    assert fields["prepare"][9:] == json.loads(argv("up")) + json.loads(argv("down"))

    def call(*args, expected=0):
        proc = sp.run([bin_dir / "ninitctl", "-p", socket, *args], timeout=6,
                      capture_output=True, text=True)
        assert proc.returncode == expected, (args, proc)
        return proc.stdout

    manager = sp.Popen([ninit, "--test-manager", plan, socket])
    try:
        wait_for((root / "waiting").exists)
        for name in ("worker", "prepare", "boot"):
            assert "State: starting" in call("status", name)
        assert not history.exists()
        (root / "release").touch()
        call("start", "boot")
        assert "State: started" in call("status", "prepare")
        assert history.read_text() == "up\n"
        call("stop", "prepare")
        assert "State: stopped" in call("status", "prepare")
        assert history.read_text() == "up\ndown\n"
        call("start", "blocked", expected=1)
        for name in ("fail", "blocked"):
            assert "Stopped because: failed" in call("status", name)
        assert history.read_text() == "up\ndown\n"
        start = time.monotonic()
        call("start", "silent", expected=1)
        elapsed = time.monotonic() - start
        assert (root / "hanging").exists()
        assert 0.70 <= elapsed < 4, elapsed
        assert "Stopped because: failed" in call("status", "silent")
        (root / "hanging").unlink()
        start = time.monotonic()
        call("start", "stubborn", expected=1)
        elapsed = time.monotonic() - start
        assert (root / "hanging").exists() and 0.6 <= elapsed < 4, elapsed
        call("start", "bad_cleanup")
        call("stop", "bad_cleanup", expected=1)
        assert "Stopped because: failed" in call("status", "bad_cleanup")
        call("start", "bad_cleanup")
        call("restart", "bad_cleanup", expected=1)
        assert "State: stopped" in call("status", "bad_cleanup")
        call("poweroff")
        assert manager.wait(timeout=5) == 0
    finally:
        if manager.poll() is None:
            manager.terminate()
            manager.wait(timeout=5)


if __name__ == "__main__":
    if len(sys.argv) == 3:
        child(*sys.argv[1:])
    else:
        with tempfile.TemporaryDirectory() as tmp:
            check(Path(tmp))
        print("Readiness fd, timeout, oneshot exit and stop command passed")
