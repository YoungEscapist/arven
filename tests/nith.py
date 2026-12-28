"""Offline compiler conformance. Never open the host's service socket."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
nith = repo / "build/nith"
manager = repo / "build/ninit"


def run(*args, ok=True):
    proc = sp.run(args, capture_output=True, timeout=15)
    assert proc.returncode == (0 if ok else 1), (args, proc)
    if not ok:
        assert proc.stderr, args
    return proc.stdout


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    first, second = root / "a.nith", root / "b.nith"
    a, b = root / "a", root / "b"
    first.write_text('''target boot { requires = [worker, base] }
service worker {
    exec = ["/bin/foo", "α β", "$HOME", ""]
    wants = [base]
    after = [idle]
}
target idle {}
target base {}
''')
    second.write_text('''# Same graph, different declaration and dependency order
target base {}
target idle {}
service worker { after = [idle] wants = [base] exec = ["/bin/foo", "α β", "$HOME", ""] }
target boot { requires = [base, worker] }
''')
    for src, out in [(first, a), (second, b)]:
        run(nith, "check", src)
        run(nith, "compile", src, out)
        run(manager, "--check", out)
    assert run(nith, "diff", first, second) == b""
    for file in ("plan", "dispatch"):
        assert (a / file).read_bytes() == (b / file).read_bytes()
    lines = (a / "plan").read_text().split("\n")
    assert lines[0] == "ninit-1"
    assert lines[3].split("\0")[7:] == [
        "?base >idle", "2000", "4", "0", "/bin/foo", "α β", "$HOME", ""]
    assert lines[4].split("\0")[7] == "+base +worker"
    second.write_text('target boot { requires = [new] } target new {}')
    assert run(nith, "diff", first, second) == b"- base\n~ boot\n- idle\n+ new\n- worker\n"
    changed = root / "changed"
    run(nith, "compile", second, changed)
    for command in ("diff", "plan"):
        old, new = a / "plan", changed / "plan"
        expected = run(nith, command, first, second)
        assert run(nith, command, "--compiled", old, new) == expected
        assert run(nith, command, "--compiled", old, old) == b""
        corrupt = root / ("corrupt-" + command)
        corrupt.write_bytes(old.read_bytes() + b"\n")
        assert run(nith, command, "--compiled", old, corrupt, ok=False) == b""
        corrupt.unlink()
        corrupt.symlink_to(old)
        assert run(nith, command, "--compiled", corrupt, new, ok=False) == b""
        corrupt.unlink()
        with corrupt.open("wb") as stream:
            stream.truncate(16 * 1024 * 1024 + 1)
        assert run(nith, command, "--compiled", old, corrupt, ok=False) == b""
    run(nith, "compile", second, a, ok=False)
    assert (a / "plan").read_bytes() == (b / "plan").read_bytes()
    for data in (b"\xff", b"", b"service boot { exec = [\"/bin/foo\"] }",
                 b"target boot { wants = [unknown] }", b"target boot { after = [boot] }",
                 b"target boot {} service foo { exec = [\"/bin/sh\", \"a\0b\"] }"):
        second.write_bytes(data)
        run(nith, "compile", second, root / "bad", ok=False)
        assert not (root / "bad").exists()
    if os.getenv("ENGINE"):
        for i, src in enumerate((first, repo / "tests/guest.nith", repo / "examples/minimal.nith")):
            out = root / f"verified-{i}"
            run(nith, "compile", src, out)
            expected = (out / "dispatch").read_bytes()
            sp.run([sys.executable, repo / "ninit/verify.py", os.environ["ENGINE"], out / "plan"],
                   timeout=130, check=True)
            assert expected == (out / "dispatch").read_bytes()
            assert len((out / "changes").read_bytes()) == 264
            run(manager, "--check", out)
print("Nith CLI, canonical output, argv, diff, invalid input and no overwrite passed")
