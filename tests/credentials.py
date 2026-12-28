"""Plan format, live round trip and execution context on a private manager."""
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import time

repo = Path(__file__).resolve().parents[1]
ninit, nith, ctl = (repo / "build" / cmd for cmd in ("ninit", "nith", "ninitctl"))


def run(*args, expected=0):
    proc = sp.run(args, text=True, capture_output=True, timeout=8)
    assert proc.returncode == expected, (args, proc)
    return proc.stderr if expected else proc.stdout


def probe(name):
    initial = Path("/proc/self/environ").read_bytes()
    if name == "empty":
        assert not initial
    else:
        assert sorted(initial.split(b"\0")) == [b"", b"A=", b"Z=one=two words"]
    with Path("events").open("a") as out:
        print(name, file=out)


def test(root):
    source, db, sock = root / "entry.nith", root / "db", root / "ctl"
    work = root / "working space"
    work.mkdir()

    def argv(name):
        # sys.executable may point at a distribution wrapper which adds
        # PYTHONNOUSERSITE. Observe only the environment supplied by ninit.
        exe = os.readlink("/proc/self/exe")
        return json.dumps([exe, "-S", str(Path(__file__).resolve()), name])

    def build(text, name):
        source.write_text(text)
        run(nith, "compile", source, root / name)
        run(ninit, "--check", root / name)
        return (root / name / "plan").read_text()

    for field in ("cwd = 0", 'cwd = "."', 'cwd = "relative"', "uid = 123",
                  "gid = 123", "groups = []", "uid = 1 groups = [2]",
                  "uid = name gid = 1", "uid = 4294967295 gid = 1",
                  "uid = 1 gid = 4294967295", "uid = 1 gid = 1 groups = [4294967295]",
                  "uid = 1 gid = 1 groups = [2, 02]", 'env = ["BAD-NAME=1"]',
                  'env = ["9A=1"]', 'env = ["=x"]', 'env = ["X"]', 'env = ["A=1","A=2"]',
                  'env = ["UNIT_SV_READY_FD=3"]', 'env = [] env = []'):
        source.write_text('target boot {} service a { exec = ["/bin/ok"] ' + field + " }")
        run(nith, "check", source, expected=1)
    for field in ('cwd = "/"', "env = []", "uid = 1 gid = 1"):
        source.write_text("target boot { " + field + " }")
        run(nith, "check", source, expected=1)

    plain = 'target boot {} service a { exec = ["/bin/ok"] cwd = "/var/lib/x" }'
    assert build(plain, "v1").startswith("ninit-1\n")
    assert build(plain.replace("cwd", "restart = on_failure cwd"), "v2").startswith("ninit-2\n")
    text = f"""
    service prepare {{
        type = oneshot exec = {argv('up')} stop_exec = {argv('down')}
        env = ["Z=one=two words", "A="] cwd = "{work}"
    }}
    service clean {{ type = oneshot exec = {argv('empty')} env = [] cwd = "{work}" }}
    service limited {{
        type = oneshot
        exec = [{json.dumps(shutil.which("touch"))}, {json.dumps(str(work / "unexpected"))}]
        uid = 45701 gid = 55112 groups = [43211, 43121]
    }}
    service retry {{ exec = ["/unused"] restart = on_failure env = [] }}
    service missing {{
        type = oneshot exec = [{json.dumps(shutil.which("touch"))}, {json.dumps(str(work / "unexpected"))}]
        env = [] cwd = "{work}/nonexistent"
    }}
    target boot {{ requires = [prepare] }}
    """
    alt = text.replace("43211, 43121", "43121, 43211").replace(
        '"Z=one=two words", "A="', '"A=", "Z=one=two words"')
    canonical = build(alt, "alt")
    data = build(text, "db")
    assert data == canonical and data.startswith("ninit-3\n")
    rows = {line.split("\0")[0]: line for line in data.splitlines()[1:]}
    assert rows["boot"].split("\0")[14:18] == ["", "", "0", "-"]
    assert rows["limited"].split("\0")[14:20] == ["45701", "55112", "2", "0", "43121", "43211"]
    assert rows["clean"].split("\0")[14:18] == ["", "", "0", "0"]
    assert rows["retry"].split("\0")[11:14] == ["1000", "3", "30000"]
    assert rows["prepare"].split("\0")[18:20] == ["A=", "Z=one=two words"]
    plan = db / "plan"

    def malformed(row, changes):
        fields = rows[row].split("\0")
        for index, value in changes.items():
            fields[index] = value
        modified = "\0".join(fields)
        plan.write_text(data.replace(rows[row] + "\n", modified + "\n"))
        run(ninit, "--check", db, expected=1)

    for index, value in [(14, "4294967295"), (15, ""), (16, "65537"),
                         (16, "1"), (16, "99999999999999999999999999999999"),
                         (17, "-"), (17, "01"), (17, "18446744073709551615"),
                         (18, "43211"), (19, "43120"), (20, "relative")]:
        malformed("limited", {index: value})
    malformed("limited", {14: "", 15: ""})
    malformed("limited", {14: "045701"})
    malformed("limited", {15: "055112"})
    malformed("limited", {16: "02"})
    malformed("limited", {18: "4294967295"})
    malformed("limited", {18: "0", 19: "0"})
    malformed("boot", {17: "0"})
    malformed("boot", {4: "/private"})
    malformed("prepare", {4: "relative"})
    malformed("prepare", {17: "1"})
    malformed("prepare", {18: "UNIT_SV_READY_FD=42"})
    malformed("prepare", {19: "A=2"})
    malformed("prepare", {18: "X=control\tvalue"})
    malformed("prepare", {18: "Y=1", 19: "B=2"})
    malformed("prepare", {20: "relative"})
    malformed("prepare", {5: "/tmp/invalid-logger"})
    malformed("prepare", {-1: "down\0/bin/fake-logger"})
    plan.write_text(data)
    if os.getenv("ENGINE"):
        sp.run([sys.executable, repo / "ninit/verify.py", os.environ["ENGINE"], plan],
               check=True, timeout=130)
    run(ninit, "--check", db)

    def call(*args, expected=0):
        return run(ctl, "-p", sock, *args, expected=expected)

    manager = sp.Popen([ninit, "--test-manager", db, sock],
                       env={**os.environ, "PARENT_ONLY": "private"})
    try:
        until = time.monotonic() + 5
        while not sock.is_socket():
            assert manager.poll() is None and time.monotonic() < until
            time.sleep(0.01)
        call("start", "boot")
        assert "State: started" in call("status", "prepare")
        assert (work / "events").read_text() == "up\n"
        assert call("snapshot", "full").endswith(data)
        assert "one=two words" not in call("snapshot")
        assert len(run(nith, "plan", "--socket", sock, source).splitlines()) == 1
        for before, after in (("Z=one=two words", "Z=changed"), (str(work), str(root))):
            plan.write_text(data.replace(before, after))
            assert "execution context" in call("rescan", expected=1)
            assert call("snapshot", "full").endswith(data)
            plan.write_text(data)
        call("rescan")
        call("start", "clean")
        call("stop", "prepare")
        assert (work / "events").read_text() == "up\nempty\ndown\n"
        # This test is intentionally run as a normal user. Never perform
        # any identity changes on a privileged host-side test runner.
        if os.geteuid() != 0:
            call("start", "limited", expected=1)
            assert "Stopped because: failed" in call("status", "limited")
        call("start", "missing", expected=1)
        assert "Stopped because: failed" in call("status", "missing")
        assert not (work / "unexpected").exists()
        call("poweroff")
        assert manager.wait(timeout=5) == 0
    finally:
        if manager.poll() is None:
            manager.terminate()
            manager.wait(timeout=5)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        probe(sys.argv[1])
    else:
        with tempfile.TemporaryDirectory() as temp:
            test(Path(temp))
        print("Credentials, cwd, clean environments, bounded wire format and live snapshots passed")
