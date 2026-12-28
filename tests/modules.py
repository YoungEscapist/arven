"""Load distinct system and user entry points without running any jobs."""
from pathlib import Path
import subprocess as sp
import tempfile

bin_dir = Path(__file__).resolve().parents[1] / "build"
nith = bin_dir / "nith"


def check(*args, errors=(), cwd=None, stdin=None):
    run = sp.run(args, capture_output=True, text=True, timeout=5, cwd=cwd, input=stdin)
    assert run.returncode == (1 if errors else 0), (args, run)
    for expected in errors:
        assert expected in run.stderr, (args, expected, run.stderr)
    return run.stdout


with tempfile.TemporaryDirectory() as tmp:
    parent = Path(tmp)
    root = parent / "project"
    modules = root / "parts"
    modules.mkdir(parents=True)
    shared = root / "common.nith"
    shared.write_text('target base {}')
    (modules / "alias.nith").symlink_to(shared)
    (modules / "desktop.nith").write_text('import "../common.nith"\ntarget session { requires=[base] }')
    (modules / "site.nith").write_text('import "alias.nith"\ntarget network { requires=[base] }')

    system = root / "system.nith"
    user = root / "user.nith"
    system.write_text('''# import "unused"
    import "parts/desktop.nith"
    target boot { requires = [session, network] }
    import "parts/site.nith"
    import "./common.nith"
    ''')
    user.write_text('import "parts/desktop.nith"\ntarget boot { requires=[session] }')
    assert check(nith, "check", system.name, cwd=root) == "OK: 4 units\n"
    assert check(nith, "check", user) == "OK: 3 units\n"
    assert check(nith, "diff", user, system) == "~ boot\n+ network\n"
    flat = root / "flat.nith"
    flat.write_text('''target session { requires=[base] }
    target network { requires=[base] }
    target base {}
    target boot { requires=[network, session] }
    ''')
    for src in (system, user, flat):
        dest = parent / src.stem
        check(nith, "compile", src, dest)
        check(bin_dir / "ninit", "--check", dest)
    assert (parent / "system/plan").read_bytes() == (parent / "flat/plan").read_bytes()
    assert check(nith, "plan", system, flat) == ""
    check(nith, "check", "/dev/stdin", stdin="target boot {}")
    check(nith, "check", "/dev/stdin", stdin='import "local.nith"', errors=["file entry point"])

    bad = root / "broken.nith"
    sub = modules / "sub.nith"
    bad.write_text('target boot {}\n  import "parts/sub.nith"')
    sub.write_text('target a {\n  unknown=[]\n}')
    check(nith, "check", bad, errors=["broken.nith:2:3:", "sub.nith:2:3:"])
    sub.write_text('# first line\n target boot {}')
    check(nith, "check", bad, errors=["duplicate unit boot", "sub.nith:2:2:", "broken.nith:1:1"])
    sub.write_text('target x {} target x {}')
    check(nith, "check", bad, errors=["duplicate unit x", "sub.nith:1:1", "sub.nith:1:13:"])
    sub.write_text('import "../broken.nith"')
    check(nith, "check", bad, errors=["import cycle", "sub.nith:1:1:", "broken.nith:2:3:"])
    sub.write_text('import "sub.nith"')
    check(nith, "check", bad, errors=["import cycle", "sub.nith:1:1:"])

    outside = parent / "project-extra"
    outside.mkdir()
    (outside / "module.nith").write_text("target escaped {}")
    (root / "escape").symlink_to(outside)
    for path, error in [
        ("", "relative import path"),
        (shared, "relative import path"),
        ("../project-extra/module.nith", "escapes project root"),
        ("escape/module.nith", "escapes project root"),
        ("parts", "regular file"),
        ("missing.nith", "missing.nith"),
    ]:
        bad.write_text(f'target boot {{}}\nimport "{path}"')
        check(nith, "compile", bad, parent / "failed", errors=["broken.nith:2:1:", error])
        assert not (parent / "failed").exists()

    for i in range(63):
        (root / str(i)).write_text(f'import "{i+1}"')
    (root / "63").write_text("target boot {}")
    check(nith, "check", root / "0")
    (root / "64").write_text('import "0"')
    check(nith, "check", root / "64", errors=["import depth exceeds 64"])

print("Independent Nith module graphs, canonical plans, diagnostics and path bounds passed")
