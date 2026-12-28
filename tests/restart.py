"""Exercise bounded native process retries on a private manager socket."""
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile
import time

repo = Path(__file__).resolve().parents[1]
ninit = repo / "build/ninit"
nith = repo / "build/nith"
ctl = repo / "build/ninitctl"


def wait_for(predicate):
    until = time.monotonic() + 6
    while not predicate():
        if time.monotonic() > until:
            raise TimeoutError("service test timed out")
        time.sleep(0.01)


def entries(path):
    return path.read_text().splitlines() if path.exists() else []


def child(name, root):
    log = root / name
    with log.open("a") as out:
        print(time.monotonic_ns(), file=out)
    attempt = len(entries(log))
    if name == "ready" and attempt > 1:
        os.write(3, b"ready\n")
        os.close(3)
        time.sleep(30)
    elif name == "ready":
        # Exit 0 before readiness is still an unsuccessful launch.
        sys.exit(0)
    elif name == "slow":
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        time.sleep(30)
    elif name == "window" and attempt == 2:
        # Keep the second launch alive beyond the previous retry window.
        time.sleep(0.45)
    elif name == "clean":
        sys.exit(0)
    elif name == "killed":
        os.kill(os.getpid(), signal.SIGKILL)
    elif name == "manual":
        time.sleep(30)
    sys.exit(7)


def check(root):
    src, db, sock = root / "test.nith", root / "db", root / "ctl"

    def service(name, options="", limit=1, delay=80, window=30000):
        argv = [sys.executable, str(Path(__file__).resolve()), name, str(root)]
        return f"""
        service {name} {{
            exec = {json.dumps(argv, ensure_ascii=False)}
            restart = on_failure
            restart_delay = {delay}ms
            restart_limit = {limit}
            restart_window = {window}ms
            {options}
        }}"""

    src.write_text("""
        target boot {}
        target anchor {}
        target dependent { requires = [ready] }
        target parent { requires = [slow] }
        service missing { exec = ["/nonexistent-ninit-test-file"] restart = on_failure }
        """ + service("crash", limit=2, delay=300)
        + service("clean") + service("killed") + service("manual")
        + service("ready", "readiness = fd")
        + service("slow", "readiness = fd start_timeout = 350ms stop_timeout = 100ms")
        + service("window", window=300)
        + service("cascade", "requires = [anchor]", delay=400)
        + service("cancel", delay=400) + service("shutdown", delay=60000))
    sp.run([nith, "compile", src, db], timeout=5, check=True)
    file = db / "plan"
    data = file.read_bytes()
    assert data.startswith(b"ninit-2\n")
    rows = {line.split(b"\0")[0]: line for line in data.splitlines()[1:]}
    crash = rows[b"crash"].split(b"\0")
    assert crash[11:14] == [b"300", b"2", b"30000"]
    assert rows[b"boot"].split(b"\0")[11:] == [b"0"] * 3

    def malformed(row, policy):
        fields = row.split(b"\0")
        fields[11:14] = policy
        file.write_bytes(data.replace(row + b"\n", b"\0".join(fields) + b"\n"))
        result = sp.run([ninit, "--check", db], timeout=5, capture_output=True)
        assert result.returncode == 1, (row, policy, result)

    malformed(rows[b"crash"], [b"0", b"2", b"30000"])
    malformed(rows[b"crash"], [b"100", b"1001", b"30000"])
    malformed(rows[b"crash"], [b"100", b"1", b"2147483647"])
    malformed(rows[b"boot"], [b"10", b"2", b"1000"])
    malformed(rows[b"boot"], [])
    file.write_bytes(data)
    if os.getenv("ENGINE"):
        sp.run([sys.executable, repo / "ninit/verify.py", os.environ["ENGINE"], file],
               check=True, timeout=130)
    sp.run([ninit, "--check", db], timeout=5, check=True)

    def call(*args, expected=0):
        result = sp.run([ctl, "-p", sock, *args], timeout=8, text=True, capture_output=True)
        assert result.returncode == expected, (args, result)
        return result.stdout

    def state(name):
        row = next(s for s in call("snapshot").splitlines() if s.startswith(name + "\t"))
        columns = row.split("\t")
        # phase, failed, restart
        return columns[1], columns[3], columns[4]

    def count(name):
        return len(entries(root / name))

    def pending(name, expected):
        wait_for(lambda: count(name) == expected and state(name) == ("down", "1", "1"))

    def finished(name, expected, failed="1"):
        wait_for(lambda: count(name) == expected and state(name) == ("down", failed, "0"))

    with (root / "log").open("w") as log:
        proc = sp.Popen([ninit, "--test-manager", db, sock], stderr=log)
        try:
            wait_for(sock.is_socket)
            assert call("snapshot", "full").endswith(data.decode())
            call("start", "crash")
            pending("crash", 1)
            assert "Automatic restart pending" in call("status", "crash")
            call("rescan")
            # A second start during the delay cannot evade the deadline.
            call("--no-wait", "start", "crash")
            pending("crash", 2)
            call("rescan")
            finished("crash", 3)
            launches = [int(s) for s in entries(root / "crash")]
            assert all(y - x >= 300_000_000 for x, y in zip(launches, launches[1:]))
            # Neither rescan nor manual start replenishes the retry budget.
            call("rescan")
            call("start", "crash")
            finished("crash", 4)
            call("start", "clean")
            finished("clean", 1, "0")
            call("start", "killed")
            finished("killed", 2)
            call("start", "missing", expected=1)
            finished("missing", 0)
            call("start", "window")
            finished("window", 3)
            call("start", "dependent")
            assert state("ready") == ("up", "0", "0") and count("ready") == 2
            assert state("dependent")[0] == "up"
            call("stop", "ready")
            assert state("dependent")[0] == "down"
            call("start", "parent", expected=1)
            finished("slow", 2)
            assert state("parent") == ("down", "1", "0")
            call("start", "manual")
            wait_for(lambda: count("manual") == 1)
            call("stop", "manual")
            call("start", "cancel")
            pending("cancel", 1)
            call("stop", "cancel")
            finished("cancel", 1, "0")
            call("start", "cascade")
            pending("cascade", 1)
            call("stop", "anchor")
            finished("cascade", 1, "0")
            time.sleep(0.5)
            assert all(count(n) == 1 for n in ("clean", "manual", "cancel", "cascade"))
            assert count("crash") == 4 and count("ready") == 2
            call("start", "shutdown")
            pending("shutdown", 1)
            # A rejected rescan leaves the queued retry and definition intact.
            changed = rows[b"shutdown"].split(b"\0")
            changed[11] = b"1000"
            file.write_bytes(data.replace(rows[b"shutdown"], b"\0".join(changed)))
            call("rescan", expected=1)
            assert call("snapshot", "full").endswith(data.decode())
            pending("shutdown", 1)
            file.write_bytes(data)
            call("poweroff")
            assert proc.wait(timeout=5) == 0
            assert count("shutdown") == 1
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
    errors = (root / "log").read_text()
    assert errors.count("ninit: missing:") == 1
    assert errors.count("ninit: crash restart limit reached") == 2


if __name__ == "__main__":
    if len(sys.argv) == 3:
        child(sys.argv[1], Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as work:
            check(Path(work))
        print("Retry window, readiness, stop, shutdown, rescan, signals and clean exit passed")
