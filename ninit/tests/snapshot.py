"""One-request snapshots, compare-and-set, slow readers and manager restarts."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import socket
import subprocess as sp
import tempfile
import time

bin_dir = Path(__file__).resolve().parents[1] / "build"
nith = bin_dir / "nith"
manager = bin_dir / "ninit"
ctl = bin_dir / "ninitctl"
sleep = json.dumps(shutil.which("sleep"))


def command(*args, ok=True):
    p = sp.run(args, capture_output=True, text=True, timeout=8)
    if ok:
        assert p.returncode == 0, (args, p)
    return p


def check(root):
    sock = root / "ctl"
    data = root / "db"
    source = root / "system.nith"

    def call(*args, ok=True):
        return command(ctl, "-p", sock, *args, ok=ok)

    def capture():
        header, *rows = call("snapshot").stdout.splitlines()
        version, token, scope, count = header.split("\t")
        assert version == "ninit-snapshot-1" and scope == "test"
        assert len(rows) == int(count)
        parsed = [row.split("\t") for row in rows]
        assert all(len(row) == 9 for row in parsed)
        return token, {row[0]: row[1:] for row in parsed}

    def start():
        process = sp.Popen([manager, "--test-manager", data, sock])
        until = time.monotonic() + 5
        while not sock.is_socket():
            if process.poll() is not None or time.monotonic() > until:
                raise RuntimeError("test manager did not start")
            time.sleep(0.01)
        return process

    def stop(process):
        if process.poll() is None:
            call("poweroff")
            assert process.wait(timeout=5) == 0

    source.write_text(f"""target boot {{ requires = [web] }}
service web {{ exec = [{sleep}, "70"] requires = [db] }}
service db {{ exec = [{sleep}, "71"] }}
""")
    command(nith, "compile", source, data)
    proc = start()
    try:
        baseline, jobs = capture()
        assert jobs["db"][0] == "up" and int(jobs["db"][1]) > 1
        assert jobs["web"][-1] == "+db" and jobs["boot"][-1] == "+web"
        assert capture() == (baseline, jobs)
        loaded = call("snapshot", "full").stdout
        assert loaded.endswith((data / "plan").read_text())
        assert (data / "plan").read_text() not in call("snapshot").stdout
        # Both controllers plan from the same observation. Only one can act.
        def contender():
            return call("--if-revision", baseline, "stop", "db", ok=False)
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = [p.result() for p in [pool.submit(contender) for _ in range(2)]]
        assert sorted(p.returncode for p in result) == [0, 1], result
        assert any("stale revision" in p.stderr for p in result), result
        stopped, jobs = capture()
        assert stopped != baseline
        assert all(row[0] == "down" for row in jobs.values())
        call("--if-revision", stopped, "start", "boot")
        # No ABA after returning to exactly the same set of active services.
        current, jobs = capture()
        assert current not in (baseline, stopped) and jobs["web"][0] == "up"
        assert "stale revision" in call("--if-revision", baseline, "stop", "web", ok=False).stderr
        call("rescan")
        assert capture()[0] != current
        # Failed reload must retain both the graph and its token.
        before = capture()
        plan = data / "plan"
        original = plan.read_bytes()
        plan.write_bytes(b"broken\n")
        assert call("rescan", ok=False).returncode == 1
        assert capture() == before
        plan.write_bytes(original)

        def churn():
            for _ in range(12):
                call("stop", "db")
                call("start", "boot")
        with ThreadPoolExecutor(max_workers=2) as pool:
            worker = pool.submit(churn)
            for _ in range(24):
                _, state = capture()
                assert set(state) == {"db", "web", "boot"}
                for dependent, dep in (("web", "db"), ("boot", "web")):
                    if state[dependent][0] == "up":
                        assert state[dep][0] == "up"
            worker.result()

        # Expiring holds are manager state. A reload cannot erase a hold.
        call("stop", "db")
        call("hold", "db", "10s")
        call("rescan")
        held, state = capture()
        assert state["db"][-2] == "down"
        assert call("start", "db", ok=False).returncode == 1
        assert call("start", "boot", ok=False).returncode == 1
        call("release", "db")
        call("start", "boot")
        for bad in ("0s", "99999999m", "20", "wrong"):
            assert call("hold", "web", bad, ok=False).returncode == 1
        call("hold", "web", "300ms")
        held, state = capture()
        assert state["web"][-2] == "up"
        time.sleep(0.35)
        released, state = capture()
        assert held != released and state["web"][-2] == "-"

        # Larger than a typical Unix socket send buffer. Do not read the
        # first response until after changing the graph's runtime state.
        source.write_text(source.read_text() + "".join(
            f"target unused{i:05d} {{}}\n" for i in range(14000)))
        big = root / "big"
        command(nith, "compile", source, big)
        (big / "plan").replace(plan)
        call("rescan")
        before, rows = capture()
        assert len(rows) == 14003
        with socket.socket(socket.AF_UNIX) as slow:
            slow.settimeout(8)
            slow.connect(str(sock))
            slow.sendall(b"snapshot 0 0 0\n")
            prefix = slow.recv(128)
            assert before.encode() in prefix
            call("stop", "boot")
            after, rows = capture()
            assert before != after and rows["boot"][0] == "down"
            tail = bytearray(prefix)
            while chunk := slow.recv(65536):
                tail.extend(chunk)
            assert tail.endswith(b"+OK\n") and b"\nboot\tup\t" in tail
    finally:
        stop(proc)

    proc = start()
    try:
        assert capture()[0] != after
        assert "stale revision" in call("--if-revision", after, "stop", "web", ok=False).stderr
    finally:
        stop(proc)


with tempfile.TemporaryDirectory() as work:
    check(Path(work))
print("Snapshot, concurrent clients, failed reload, 14003 jobs and stalled reader passed")
