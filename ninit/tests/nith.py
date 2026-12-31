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
    # Requests precede dependency resolution. Named pipes would block a
    # reader that tried to open a lock, an import or a declared etc file.
    project = root / "requests"
    project.mkdir(mode=0o700)
    (project / "etc").mkdir()
    for path in ("catalog.lock", "other.nith", "etc/hosts"):
        os.mkfifo(project / path)
    source = project / "system.nith"
    system = 'system { hostname = "private" init = ninit desktop = console etc = ["hosts"] }\n'
    packages = 'packages "catalog.lock" "x86_64-linux" '
    services = ('service app { exec = ["pkg:hello/hello", "private-argument"] }\n'
                'target boot { requires = [app] }\n')
    wanted = packages + '[ripgrep, hello, My_App-2, 9a]\n'
    good = '# packages "not-a-lock"\n' + system + wanted + services
    source.write_text(good)
    assert run(nith, "requests", source) == b"9a\nMy_App-2\nhello\nripgrep\n"
    assert run(nith, "requests", "--with-system", source) == b"x86_64-linux\n9a\nMy_App-2\nhello\nripgrep\n"
    arm = system + packages.replace("x86_64-linux", "aarch64-linux") + '[ripgrep] optional [hello, file]\n' + services
    source.write_text(arm)
    assert run(nith, "requests", "--with-system", source) == b"aarch64-linux\nfile\nhello\nripgrep\n"
    assert run(nith, "retarget", source, "x86_64-linux") == arm.replace("aarch64-linux", "x86_64-linux").encode()
    assert run(nith, "retarget", source, "aarch64-linux") == source.read_bytes() == arm.encode()
    assert run(nith, "retarget", source, "riscv64-linux", ok=False) == b""
    assert run(nith, "retarget", source, "x86_64-linux", "output", ok=False) == b""
    legacy = sp.run([nith, "requests", source], capture_output=True, timeout=5)
    assert legacy.returncode == 1 and not legacy.stdout
    assert legacy.stderr == b"nith: 2:1: expected catalog.lock for x86_64-linux\n"
    source.write_text(system + services + packages + '[hello]')
    assert run(nith, "requests", source) == b"hello\n"
    source.write_text(system + packages + '[ripgrep] # available offline\n'
                      'optional # not installed on boot\n[which, file]\n' + services)
    assert run(nith, "requests", source) == b"file\nripgrep\nwhich\n"
    source.write_text(system + packages + '[optional, hello] optional [file]\n' + services)
    assert run(nith, "requests", source) == b"file\nhello\noptional\n"
    source.write_text(system + packages + '[optional-test, hello] optional [file]\n'
                      + services.replace("app", "optional-test"))
    assert run(nith, "requests", source) == b"file\nhello\noptional-test\n"
    limit = ["a" * 128] + [f"pkg{i}" for i in range(127)]
    source.write_text(system + packages + '[' + ','.join(limit[::-1]) + ']')
    assert run(nith, "requests", source) == ("\n".join(sorted(limit)) + "\n").encode()
    source.write_text(system + packages + '[pkg0] optional [' + ','.join(limit[:1] + limit[2:]) + ']')
    assert run(nith, "requests", source) == ("\n".join(sorted(limit)) + "\n").encode()
    for bad in (
        "", system, wanted, wanted + system, system + system + wanted, good + wanted,
        good + 'import "other.nith"', good + 'service bad { exec = ["/bin/sh"]',
        good + 'target broken { extra = [] }', good + 'service bad {}',
        good.replace('hostname = "private"', ''), good.replace('init = ninit', ''),
        good.replace('init = ninit', 'init = ninit init = ninit'),
        good.replace('init = ninit', 'init = ninit unknown = x'),
        good.replace('catalog.lock', './catalog.lock'), good.replace('catalog.lock', 'nit.lock'),
        good.replace('x86_64-linux', 'riscv64-linux'), system + packages, system + packages + '[]',
        arm + 'import "other.nith"', arm + wanted, arm.replace('catalog.lock', 'nit.lock'),
        system + packages + '[ripgrep, ripgrep]', system + packages + '["quoted"]',
        system + packages + '[a.b]', system + packages + '[_name]', system + packages + '[a,]',
        system + packages + '[' + 'z' * 129 + ']', system + packages + '[a] [b]',
        system + packages + '[' + ','.join(limit + ["extra"]) + ']',
        system + packages + '[extra] optional [' + ','.join(limit) + ']',
        system + packages + 'optional [a]', system + packages + '[] optional [a]',
        system + packages + '[a] optional', system + packages + '[a] optional []',
        system + packages + '[a] optional [a]', system + packages + '[a] optional [b, b]',
        system + packages + '[a] optional [b] optional [c]',
        system + packages + '[a] optional ["b"]', system + packages + '[a] optional [_bad]',
        system + packages + '[a] optional [' + 'b' * 129 + ']',
        system + packages + '[a] optionalExtra [b]', system + packages + '[a] optional [b] other',
        good + 'optional [file]',
    ):
        source.write_text(bad)
        assert run(nith, "requests", source, ok=False) == b""
        assert run(nith, "requests", "--with-system", source, ok=False) == b""
        assert run(nith, "retarget", source, "aarch64-linux", ok=False) == b""
    source.write_bytes(good.encode() + b'\xff')
    assert run(nith, "requests", source, ok=False) == b""
    bound = 2 * 1024 * 1024
    source.write_bytes((good + '#').encode().ljust(bound, b'a'))
    assert run(nith, "requests", source) == b"9a\nMy_App-2\nhello\nripgrep\n"
    assert run(nith, "retarget", source, "aarch64-linux", ok=False) == b""
    assert run(nith, "retarget", source, "x86_64-linux") == source.read_bytes()
    alias = project / "alias.nith"
    alias.symlink_to(source)
    for rejected in (alias, project, project / "absent", project / "other.nith"):
        assert run(nith, "requests", rejected, ok=False) == b""
        assert run(nith, "requests", "--with-system", rejected, ok=False) == b""
        assert run(nith, "retarget", rejected, "aarch64-linux", ok=False) == b""
    with source.open("ab") as stream:
        stream.write(b'a')
    assert run(nith, "requests", source, ok=False) == b""
    assert run(nith, "requests", "--with-system", source, ok=False) == b""
    assert run(nith, "requests", "--with-system", source, "extra", ok=False) == b""
    assert run(nith, "requests", "--wrong", source, ok=False) == b""
    assert run(nith, "requests", source, "extra", ok=False) == b""
    assert run(nith, "requests", ok=False) == b""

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
    assert run(nith, "commands", "--compiled", changed / "plan") == b""
    source = root / "commands.nith"
    source.write_text("""
        service idle {
            type = oneshot
            after = [worker]
            exec = ["/opt/one shot", "private"]
            stop_exec = ["/opt/stop", "private"]
            env = ["TOKEN=private"]
            log = "/tmp/private"
        }
        service worker { exec = ["/worker", "private"] }
        target boot { requires = [worker] }
    """)
    run(nith, "compile", source, root / "commands")
    source.unlink()
    plan = root / "commands/plan"
    assert run(nith, "commands", "--compiled", plan) == (
        b"worker\texec\t/worker\nidle\texec\t/opt/one shot\nidle\tstop_exec\t/opt/stop\n")
    broken = root / "broken"
    for data in (plan.read_bytes() + b"\n", plan.read_bytes().replace(b"/tmp/private", b"private")):
        broken.write_bytes(data)
        proc = sp.run([nith, "commands", "--compiled", broken], capture_output=True, timeout=5)
        assert proc.returncode == 1 and not proc.stdout and b"private" not in proc.stderr, proc
    broken.unlink()
    broken.symlink_to(plan)
    for args in ((plan,), ("--compiled", first), ("--compiled", broken), ("--compiled", plan, plan)):
        assert run(nith, "commands", *args, ok=False) == b""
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
print("Nith CLI, offline requests, canonical output, argv, diff, invalid input and no overwrite passed")
