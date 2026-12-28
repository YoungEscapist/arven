"""Manager invariants independent of the Nith transaction client."""
import os
from pathlib import Path
import subprocess as sp
import tempfile
import time

b = Path(__file__).resolve().parents[1] / "build"
nith, ninit, ctl = (b / name for name in ("nith", "ninit", "ninitctl"))


def run(*args, expected=0):
    p = sp.run(args, text=True, capture_output=True, timeout=8)
    assert p.returncode == expected, (args, p)
    return p.stderr if expected else p.stdout


def exercise(work):
    root, entry = work / "private", work / "a.nith"
    entry.write_text("target boot {}")
    run(nith, "init-state", entry, root)
    run(nith, "init-state", entry, root, expected=1)
    assert root.stat().st_mode & 0o777 == 0o700
    assert os.readlink(root / "current") == "generations/1"
    entry.write_text("target base {} target boot { requires = [base] }")
    run(nith, "compile", entry, root / "generations/2")
    run(nith, "compile", entry, root / "generations/3")
    (root / "generations/3/plan").write_text("broken\n")
    (root / "generations/4").symlink_to("2")
    root.chmod(0o755)
    assert "private directory" in run(ninit, "--sandbox-manager", root, expected=1)
    root.chmod(0o700)

    def call(*args, expected=0):
        return run(ctl, "-p", root / "ctl", *args, expected=expected)

    def revision():
        header = call("snapshot").splitlines()[0].split("\t")
        assert header[2].startswith("sandbox@")
        return header[1]

    m = sp.Popen([ninit, "--sandbox-manager", root])
    try:
        until = time.monotonic() + 5
        while not (root / "ctl").is_socket():
            assert m.poll() is None and time.monotonic() < until
            time.sleep(0.01)
        assert "already running" in run(ninit, "--sandbox-manager", root, expected=1)
        assert "use nith apply" in call("rescan", expected=1)
        assert "guarded" in call("activate", "2", expected=1)
        old = revision()
        for bad in ("2", "3", "4", "../2", "+2", "02", "0", "999999999999999999999"):
            call("--if-revision", old, "activate", bad, expected=1)
            assert revision() == old
            assert os.readlink(root / "current") == "generations/1"
        call("--if-revision", old, "stop", "boot")
        assert "stale" in call("--if-revision", old, "activate", "2", expected=1)
        assert os.readlink(root / "current") == "generations/1"
        call("--if-revision", revision(), "activate", "2")
        assert os.readlink(root / "current") == "generations/2"
        call("start", "boot")
        assert "State: started" in call("status", "base")
        call("poweroff")
        assert m.wait(timeout=5) == 0
    finally:
        if m.poll() is None:
            m.terminate()
            m.wait(timeout=5)


with tempfile.TemporaryDirectory() as temp:
    exercise(Path(temp))
print("Guarded generation activation, malformed plans and private manager lock passed")
