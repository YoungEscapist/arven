"""Plan against the running graph, including runtime drift and expiring holds."""
import json
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import time

bin_dir = Path(__file__).resolve().parents[1] / "build"
nith = bin_dir / "nith"
sleep = json.dumps(shutil.which("sleep"))


def run(*args, expected=0):
    p = sp.run(args, text=True, capture_output=True, timeout=5)
    assert p.returncode == expected, (args, p)
    return p.stdout if not expected else p.stderr


def test(root):
    socket, db, source = root / "ctl", root / "db", root / "entry.nith"
    initial = f"""
    service stable {{ exec = [{sleep}, "70"] wants = [db] }}
    service db {{ exec = [{sleep}, "71"] }}
    service web {{ restart = on_failure exec = [{sleep}, "72"] requires = [db] }}
    service helper {{ type = oneshot exec = [{sleep}, "0"] }}
    target boot {{ requires = [stable, web] after = [helper] }}
    """
    source.write_text(initial)
    run(nith, "compile", source, db)

    def call(*args, expected=0):
        return run(bin_dir / "ninitctl", "-p", socket, *args, expected=expected)

    def preview(expected=0):
        data = run(nith, "plan", "--socket", socket, source, expected=expected)
        if expected:
            return data
        header, *actions = data.splitlines()
        assert header.startswith("revision ") and header.endswith(" test")
        return header.split()[1], actions

    m = sp.Popen([bin_dir / "ninit", "--test-manager", db, socket])
    try:
        until = time.monotonic() + 5
        while not socket.is_socket():
            if m.poll() is not None or time.monotonic() > until:
                raise RuntimeError("no test manager")
            time.sleep(0.01)
        first, steps = preview()
        assert not steps
        listing = run(nith, "ps", "--socket", socket)
        header, *table = listing.splitlines()
        assert header == "SERVICE\tSTATE\tPID\tTYPE" and len(table) == 5, listing
        states = {row[0]: row[1:] for row in (line.split("\t") for line in table)}
        assert states["helper"] == ["down", "-", "scripted"], listing
        assert states["boot"] == ["up", "-", "internal"], listing
        pid = states["db"][1]
        assert int(pid) > 1 and Path(f"/proc/{pid}/comm").read_text().strip() == "sleep", listing
        assert run(nith, "ps", "--socket", socket, "db") == f"{header}\ndb\tup\t{pid}\tprocess\n"
        assert "unknown unit" in run(nith, "ps", "--socket", socket, "absent", expected=1)
        assert preview() == (first, [])
        call("stop", "db")
        assert "db\tdown\t-\tprocess" in run(nith, "ps", "--socket", socket, "db")
        assert preview()[1] == ["start db", "start web", "start boot"]
        assert "stale revision" in call("--if-revision", first, "start", "boot", expected=1)
        call("hold", "db", "10s")
        assert not preview()[1]
        call("start", "helper")
        assert preview()[1] == ["stop helper"]
        call("hold", "helper", "10s")
        assert not preview()[1]
        source.write_text(initial.replace("helper", "spare"))
        assert "release temporary holds" in preview(expected=1)
        source.write_text(initial)
        call("release", "db")
        call("start", "boot")
        call("hold", "web", "10s")
        call("stop", "db")
        call("hold", "db", "10s")
        assert "conflicting temporary holds" in preview(expected=1)
        call("release", "web")
        call("release", "db")
        call("start", "boot")
        call("hold", "helper", "400ms")
        assert not preview()[1]
        time.sleep(0.45)
        assert preview()[1] == ["stop helper"]
        call("stop", "helper")
        source.write_text(initial.replace('"72"', '"73"'))
        assert preview()[1] == ["stop boot", "stop web", "rescan", "start web", "start boot"]
        # The read-only client must not act on the graph.
        assert "State: started" in call("status", "web")
        call("poweroff")
        assert m.wait(timeout=5) == 0
    finally:
        if m.poll() is None:
            m.terminate()
            m.wait(timeout=5)


with tempfile.TemporaryDirectory() as tmp:
    test(Path(tmp))
print("Live plan, drift, isolated helper, conflicting and expired holds passed")
