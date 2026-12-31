"""Validate the workload policy and wire format without touching host cgroups."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
ninit, nith = (repo / "build" / cmd for cmd in ("ninit", "nith"))


def run(*args, expected=0, **kwargs):
    proc = sp.run(args, text=True, capture_output=True, timeout=8, **kwargs)
    assert proc.returncode == expected, (args, proc)
    return proc.stderr if expected else proc.stdout


def test(root):
    template = '''service task { exec = ["/unused"] %s }
                  service keep { exec = ["/unused"] }
                  target boot { requires = [task, keep] }'''
    src, db = root / "entry.nith", root / "ninit-work"
    old = root / "old.nith"
    old.write_text(template % "")
    run(nith, "compile", old, root / "legacy")
    legacy = (root / "legacy/plan").read_text()
    assert legacy.startswith("ninit-1\n")
    steps = "stop boot\nstop task\nrescan\nstart task\nstart boot\n"
    for workload in ("background", "interactive", "normal"):
        src.write_text(template % f"workload = {workload}")
        assert run(nith, "diff", old, src) == "~ task\n"
        assert run(nith, "plan", old, src) == steps
        assert run(nith, "plan", src, old) == steps
        assert run(nith, "plan", src, src) == ""
        assert "workload" in run(nith, "dinit", src, root / "dinit", expected=1)
        assert not (root / "dinit").exists()
        old.write_text(src.read_text())

    # Even explicit normal needs a separate leaf. With no workload, the
    # compiler keeps the original eleven fixed fields and the previous argv.
    run(nith, "compile", src, db)
    run(ninit, "--check", db)
    plan = db / "plan"
    data = plan.read_text()
    assert data.startswith("ninit-5\n")
    rows = {line.split("\0")[0]: line for line in data.splitlines()[1:]}
    fields = {name: row.split("\0") for name, row in rows.items()}
    assert fields["task"][22:] == ["normal", "/unused"]
    assert fields["keep"][22:] == ["", "/unused"]
    assert fields["boot"][22:] == [""]
    stripped = ["\0".join(f[:11] + f[23:]) for f in fields.values()]
    assert "ninit-1\n" + "\n".join(stripped) + "\n" == legacy
    if os.getenv("ENGINE"):
        sp.run([sys.executable, repo / "ninit/verify.py", os.environ["ENGINE"], plan],
               check=True, timeout=130)
        run(ninit, "--check", db)

    for name, value in [("boot", "background"), ("task", ""), ("task", "Normal"),
                        ("task", "100"), ("task", "high"), ("task", "normal\0junk")]:
        f = fields[name][:]
        f[22] = value
        plan.write_text(data.replace(rows[name] + "\n", "\0".join(f) + "\n"))
        run(ninit, "--check", db, expected=1)
    for malformed in (data.replace("ninit-5", "ninit-4"),
                      data.replace("normal\0", ""), data.replace("normal\0", "normal")):
        plan.write_text(malformed)
        run(ninit, "--check", db, expected=1)
    plan.write_text(data)

    # Refuse the graph at load time, before binding any control socket.
    reason = "cgroup limits require PID 1"
    assert reason in run(ninit, "--test-manager", db, root / "ctl", expected=1)
    assert not (root / "ctl").exists()
    if os.geteuid() != 0:
        assert reason in run(ninit, "--user", "work", expected=1,
                             env={**os.environ, "XDG_RUNTIME_DIR": str(root)})
        assert not (db / "ctl").exists()
    state = root / "state"
    run(nith, "init-state", src, state)
    assert reason in run(ninit, "--sandbox-manager", state, expected=1)
    assert not (state / "ctl").exists()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        test(Path(work))
    print("Workload plans, changes, malformed records and manager refusals passed")
