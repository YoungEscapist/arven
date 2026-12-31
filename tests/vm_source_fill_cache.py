#!/usr/bin/env python3
"""Stop a two-pass build halfway, resume, and recheck all results without QEMU."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

from vm_source_build_only import PROBE, inventory
from vm_source_builder import environment
from vm_source_cache import snapshot
from vm_universal import require
import source_console as app


# Only the wrapper fails. The builder, archive and published entries are untouched.
STOP = """
import os
if os.environ.get("STOP") == "1":
    with open(os.environ["TRACE"]) as trace:
        if len(trace.readlines()) == 3:
            raise SystemExit(75)
"""


def exercise(args, work):
    system = app.arm.TARGET if args.arm else app.X86
    other = app.X86 if args.arm else app.arm.TARGET
    fixtures = args.results.resolve(strict=True)
    archive = args.archive.resolve(strict=True)
    cache = work / "cache"
    cache.mkdir(mode=0o700)
    # This entry must not shorten the requested architecture's plan.
    foreign = cache / f"{other}-header"
    shutil.copytree(fixtures / other / "header", foreign)
    other_before = snapshot(foreign)
    trace = work / "started"
    runner = work / "qemu-probe"
    runner.write_text(f"#!{sys.executable} -I\n" + STOP + PROBE)
    runner.chmod(0o500)
    env = environment(work, system)
    key = "QEMU_AARCH64" if args.arm else "QEMU"
    env.update(TRACE=str(trace), EMULATOR=env[key], LC_ALL="C")
    env[key] = str(runner)
    unavailable = dict(PATH=str(work / "absent"), HOME=str(work), TMPDIR=str(work), LC_ALL="C")
    cmd = [sys.executable, "-I", archive, "--system", system, "--fill-cache", cache]
    if args.tcg:
        cmd.append("--tcg")

    def run(planned, started, *, plan=False, stop=False):
        before = snapshot(cache)
        trace.write_text("")
        entries = [*cmd, "--plan"] if plan else cmd
        local = {**env, "STOP": str(int(stop))} if started else unavailable
        result = sp.run(entries, cwd=work, env=local, stdin=sp.DEVNULL, capture_output=True, timeout=600)
        guests = trace.read_text().splitlines()
        accel = "tcg" if args.arm or args.tcg else "kvm"
        require(guests == [f"builder {accel}"] * started, (guests, result.stderr[-300:]))
        require(f"{planned} disposable build VMs, no activation or session".encode() in result.stdout,
                "unexpected plan after interruption")
        require(b"Traceback" not in result.stderr and b"Offline VM." not in result.stdout,
                "traceback or interactive session")
        if stop:
            require(result.returncode == 1 and b"disposable build failed" in result.stderr, "missing refusal")
        else:
            require(result.returncode == 0, (result.returncode, result.stderr[-300:]))
            if not plan:
                require(f"started {started} build VMs.".encode() in result.stdout, "guest count mismatch")
        if not started:
            require(before == snapshot(cache), "plan or complete hit modified cache")

    run(8, 0, plan=True)
    run(8, 3, stop=True)
    first = cache / f"{system}-include"
    require(set(cache.iterdir()) == {first, foreign}, "partial or missing publication")
    require(inventory(first) == inventory(fixtures / system / "include"), "unverified initial entry")
    saved = snapshot(first)
    run(6, 0, plan=True)
    run(6, 6)
    require(snapshot(first) == saved and snapshot(foreign) == other_before, "an older result changed")
    for name in app.trial.NAMES.values():
        require(inventory(cache / f"{system}-{name}") == inventory(fixtures / system / name), name)
    run(0, 0, plan=True)
    run(0, 0)
    print("PASS", system, "3 guests before failure, no partial header, 6 after resume, 0 on replay")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--arm", action="store_true")
    parser.add_argument("--tcg", action="store_true")
    args = parser.parse_args()
    require(os.getuid() and os.geteuid(), "use an ordinary account")
    with tempfile.TemporaryDirectory(prefix="source-fill-") as work:
        exercise(args, Path(work))
