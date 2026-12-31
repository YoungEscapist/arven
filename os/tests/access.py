"""Exercise the actual Nith compiler, unprivileged simulator and build-time cross-check."""
import argparse
import json
import os
import shutil
from pathlib import Path
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import access_policy as access  # noqa: E402


def cli(plan, *query, passwd=access.ACCOUNT_FILE, status=0, marker=b""):
    cmd = [access.CLIENT, "--plan", plan, "--passwd", passwd, *query]
    proc = sp.run(cmd, input=b"", capture_output=True, timeout=5,
                  env={"PATH": "/no-programs", "USER": "root", "HOME": "/root", "LOGNAME": "root",
                       "LC_ALL": "C", "PYTHONUTF8": "1"})
    assert proc.returncode == status and marker in proc.stdout + proc.stderr, (query, proc)
    assert bool(proc.stderr) == (status == 2)
    if status:
        assert (proc.stderr or proc.stdout).startswith(b"deny:")
    return proc.stdout


def exercise(work, engine):
    source = ROOT / "configs/console/access.nith"
    nith = ROOT / "build/nith-host"
    proposal = access.compile_policy(source, nith, engine)
    assert len(proposal.rules) == 3 and proposal.provider == "doas-rs"
    plan = work / "plan"
    plan.write_bytes(proposal.data)
    cli(plan, "check", marker=b"3 rules")
    cli(plan, "list-self", status=2, marker=b"invalid request")
    cli(plan, "diff-self", str(plan), status=2, marker=b"invalid request")
    cli(plan, "explain-self", "--", "/bin/id", "-u", status=2, marker=b"invalid request")
    exact = ["explain", "demo", "root", "--", "/bin/id", "-u"]
    cli(plan, *exact, marker=b"authentication required (not executed)")
    cli(plan, "explain", "nobody", "root", "--", "/bin/id", "-u",
        status=1, marker=b"no rules for subject")
    for name, tool in (("engine", engine), ("nith", nith)):
        (work / name).symlink_to(Path(tool).absolute())
    run = sp.run([sys.executable, ROOT / "tools/access_policy.py", source,
                  "--nith", "./nith", "--engine", "./engine"], cwd=work, capture_output=True, timeout=15)
    assert run.returncode == 0 and b"doas-rs (3 rules)" in run.stdout
    for request, why in [
        (["other", "root", "--", "/bin/id", "-u"], b"subject"),
        (["demo", "other", "--", "/bin/id", "-u"], b"target"),
        (["demo", "root", "--", "/bin/id", "-u", ""], b"arguments"),
        (["demo", "root", "--", "/bin/id", "-u -g"], b"arguments"),
        (["demo", "root", "--", "/bin/sh"], b"explicit deny"),
        (["demo", "root", "--", "/bin/id"], b"arguments"),
        (["demo", "root", "--", "/usr/bin/id", "-u"], b"command"),
        (["demo", "root", "--", "/bin/id", "-u\n"], b"arguments"),
    ]:
        cli(plan, "explain", *request, status=1, marker=why)
    for malformed in ([], ["run", *exact[1:]], ["exec"], [*exact[:3], "/bin/id", "-u"],
                      ["check", "extra"], ["--authenticate", *exact], ["check", b"\xff"]):
        cli(plan, *malformed, status=2)
    canary = work / "not-created"
    example = proposal.data.replace(b"/bin/id\t-u", b"/bin/echo\t$(touch " + os.fsencode(canary) + b")")
    plan.write_bytes(example)
    cli(plan, "explain", "demo", "root", "--", "/bin/echo", f"$(touch {canary})",
        marker=b"not executed")
    assert not canary.exists()
    for bad in (b"", proposal.data[:-1], proposal.data + b"bad\n", proposal.data.replace(b"1000", b"1001"),
                proposal.data.replace(b"permit", b"allow"), proposal.data.replace(b"doas-rs", b"unknown"),
                proposal.data.replace(b"permit", b"\x00permit"), proposal.data + b"\xff", b"x" * 65537):
        plan.write_bytes(bad)
        cli(plan, *exact, status=2)
    plan.write_bytes(proposal.data)
    alt = work / "passwd"
    alt.write_bytes(access.ACCOUNT_FILE.read_bytes().replace(b"demo:", b"guest:"))
    cli(plan, *exact, passwd=alt, status=2, marker=b"account")
    (work / "symlink").symlink_to(plan)
    os.mkfifo(work / "pipe")
    for item in ("symlink", "pipe", "not-here", "."):
        cli(work / item, "check", status=2)
    (work / "link").hardlink_to(plan)
    cli(plan, *exact, status=2)
    (work / "link").unlink()
    (work / "etc").mkdir()
    for name in ("passwd", "group"):
        (work / "etc" / name).write_bytes((source.parent / "etc" / name).read_bytes())
    profile = work / "system.nith"
    # Keep argument boundaries intact from the Nith parser to the simulator.
    args = ['Русское имя', 'a "quote"', "one\\two", "*", ""]
    row = ["demo", "root", "/bin/test", *args]
    profile.write_text('system { hostname = "test" init = ninit etc = ["passwd"] '
                       'access = { provider = doas-rs permit = [' + json.dumps(row, ensure_ascii=False)
                       + '] deny = [["demo", "root", "/bin/test"]] } }\ntarget boot {}\n')
    edge = access.compile_policy(profile, nith, engine)
    plan.write_bytes(edge.data)
    base = ["explain", *row[:2], "--", row[2]]
    cli(plan, *base, *args, marker=b"not executed")
    cli(plan, *base, status=1, marker=b"explicit deny")
    for different in (args[:-1], ["", *args[:-1]], [" ".join(args)], [*args, ""],
                      [args[1], args[0], *args[2:]], [*args[:3], "anything", ""]):
        cli(plan, *base, *different, status=1, marker=b"arguments")
    header, first, second = edge.data.splitlines(keepends=True)
    for bad in (header + second + first, edge.data.replace(b"\n", b"\r\n"),
                edge.data.replace(b"\t2\n", b"\t02\n"), header + second,
                edge.data.replace(b"\t1000\t", b"\t01000\t")):
        plan.write_bytes(bad)
        cli(plan, "check", status=2)
    profile.write_text(source.read_text().replace("provider = doas-rs", "provider = sudo-rs"))
    sudo = access.compile_policy(profile, nith, engine)
    assert sudo.provider == "sudo-rs" and sudo.rules == proposal.rules
    try:
        access.stage(work, sudo)
    except ValueError as exc:
        assert "test VM" in str(exc)
    else:
        raise AssertionError("installable image accepted the lab-only provider")
    profile.write_text('system { hostname = "test" init = ninit }\ntarget boot {}\n')
    off = access.compile_policy(profile, nith, engine)
    assert off.provider == "none" and access.stage(work, off) == b""
    plan.write_bytes(off.data)
    cli(plan, *exact, status=1, marker=b"disabled")
    alt.write_bytes(b"bad")
    for unused in (alt, work / "not-here", work / "pipe"):
        cli(plan, "check", passwd=unused, marker=b"none (0 rules)")
        cli(plan, *exact, passwd=unused, status=1, marker=b"disabled")
    plan.write_bytes(proposal.data)
    for invalid in (alt, work / "not-here", work / "pipe"):
        cli(plan, "check", passwd=invalid, status=2)
    boundary = [["demo", "root", "/bin/test", str(i).zfill(2), "ё" * 128, "b" * 256, "c" * 256,
                 "", *([""] * 11)] for i in range(64)]
    header = "nith-access-1\tdoas-rs\t64\n"
    body = "".join("permit\t1000\t" + "\t".join(row) + "\n" for row in boundary)
    padding = 65536 - len((header + body).encode())
    for i, row in enumerate(boundary):
        row[7] = "d" * (padding // 64 + int(i < padding % 64))
    profile.write_text('system { hostname = "test" init = ninit etc = ["passwd"] '
                       'access = { provider = doas-rs permit = ' + json.dumps(boundary, ensure_ascii=False)
                       + ' } }\ntarget boot {}\n')
    maximum = access.compile_policy(profile, nith, engine)
    assert len(maximum.data) == 65536 and len(maximum.rules) == 64
    plan.write_bytes(maximum.data)
    cli(plan, "check", marker=b"64 rules")
    for fake in (shutil.which("true"), shutil.which("false")):
        assert fake is not None
        try:
            access.compile_policy(source, nith, fake)
        except ValueError:
            continue
        raise AssertionError("broken build-time check was accepted")
    valid = b"".join(v + b"\n" for v in access.matrix(engine).values())
    for bad in (valid[:-1], valid.replace(b"\n", b"\r\n"), valid.replace(b"\n", b"\r", 1),
                valid.replace(b"1", b"2", 1)):
        with patch.object(access, "run", return_value=(0, bad)):
            try:
                access.matrix(engine)
            except ValueError:
                continue
            raise AssertionError("invalid Rattle decisions were accepted")
    access.check_confirmation(engine)
    for bad in (b"0\n" * 32, b"0\n" * 31 + b"2\n\n", b"2\n" * 32):
        with patch.object(access, "run", return_value=(0, bad)):
            try:
                access.check_confirmation(engine)
            except ValueError:
                continue
            raise AssertionError("incorrect Rattle confirmation accepted")
    for invalid in (b"confirm", b"confirm 1 1 1 1", b"confirm 1 1 1 1 1 0", b"confirm 2 1 1 1 1",
                    b"snapshot", b"snapshot 1 1 0 1 0 0 0", b"snapshot 1 1 0 1 0 0 0 0 1",
                    b"snapshot 1 1 0 1 0 0 0 2", b"snapshot 1 1 0 1 0 0 x 0"):
        probe = sp.run([engine], input=invalid + b"\n", capture_output=True, timeout=5)
        assert probe.returncode == 2 and probe.stdout == b"" and probe.stderr == b""
    before = b"access 1 1 1 1 1 1 0 0"
    for bad in (b"", b"access", before[:-2], before + b" 1", before[:-1] + b"2",
                before.replace(b"access", b"other"), before + b" x"):
        proc = sp.run([engine], input=bad + b"\n", capture_output=True, timeout=5)
        assert not proc.stdout and proc.returncode != 0
    print("PASS Nith to Rust and Rattle, exact argv, disabled provider, identity, malformed inputs and no execution")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, default=access.ORACLE)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        exercise(Path(folder), args.engine)
