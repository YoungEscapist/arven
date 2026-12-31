#!/usr/bin/env python3
"""Verify Source Lab results without a user console, including a no-QEMU replay."""
import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

from vm_source_builder import environment
from vm_source_try import CASES, check_builds
from vm_universal import require
import source_console as app

# Reject a console, network or disk before launching any guest. Count processes
# independently of the builder progress lines. Only the emulator sees the fds.
PROBE = r"""
import os
import sys
args = sys.argv[1:]
def option(key):
    if args.count(key) != 1:
        raise SystemExit("missing required QEMU option")
    return args[args.index(key)+1]
if (option("-nic") != "none" or option("-serial") != "stdio" or option("-display") != "none"
        or not {"-nodefaults", "-no-user-config", "-no-reboot"} <= set(args)
        or set(args) & {"-drive", "-device", "-blockdev", "-netdev", "-virtfs", "-fsdev", "-hda"}):
    raise SystemExit("unexpected devices")
cmdline = option("-append").split()
if "nixith.source-test=1" not in cmdline or "nixith.source-results=1" in cmdline:
    raise SystemExit("unexpected activation guest")
for name in ("-kernel", "-initrd"):
    path = option(name)
    if not path.startswith("/proc/self/fd/") or not os.readlink(path).startswith("/memfd:"):
        raise SystemExit("expected anonymous inputs")
role = "compiler" if "nixith.options-test=1" in cmdline else "builder"
with open(os.environ["TRACE"], "a") as out:
    print(role, option("-accel"), file=out)
binary = os.environ["EMULATOR"]
os.execv(binary, [binary, *args])
"""


def inventory(folder):
    require(folder.is_dir() and not folder.is_symlink() and stat.S_IMODE(folder.stat().st_mode) == 0o700,
            "result directory must be private")
    for item in folder.iterdir():
        info = item.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o400,
                "unexpected result permissions or links")
    return {f.name: f.read_bytes() for f in folder.iterdir()}


def exercise(args, work):
    system = app.arm.TARGET if args.arm else app.X86
    engine = "tcg" if args.arm or args.tcg else "kvm"
    archive = args.archive.resolve(strict=True)
    fixtures = args.results.resolve(strict=True) / system
    cache = work / "cache"
    cache.mkdir(mode=0o700)
    trace = work / "launches"
    trace.touch()
    empty = work / "empty"
    empty.mkdir()
    dormant = dict(PATH=str(empty), HOME=str(empty), TMPDIR=str(work), LC_ALL="C")
    if not args.offline:
        runner = work / "qemu-probe"
        runner.write_text(f"#!{sys.executable} -I\n" + PROBE)
        runner.chmod(0o500)
        env = environment(work, system)
        key = "QEMU_AARCH64" if args.arm else "QEMU"
        env.update(TRACE=str(trace), EMULATOR=env[key], LC_ALL="C")
        env[key] = str(runner)

    def cli(*flags, execute=False, refused=None):
        trace.write_text("")
        run = sp.run([sys.executable, "-I", archive, *flags], cwd=work,
                     stdin=sp.DEVNULL, capture_output=True, timeout=600 if execute else 40,
                     env=env if execute else dormant)
        combined = run.stdout + run.stderr
        require(b"Traceback" not in combined and b"source> " not in combined
                and b"Offline VM." not in combined and b"private-comment" not in combined,
                "traceback, private comment or interactive shell")
        if refused is not None:
            require(run.returncode > 0 and refused in run.stderr, ("expected refusal", run.returncode, run.stderr[-250:]))
        else:
            require(run.returncode == 0, ("build-only failed", run.returncode, run.stderr[-300:]))
        return run

    with zipfile.ZipFile(archive) as source:
        _, projects, locks = app.validate(source)
    for case in ("header", "array", "include", "hex"):
        key = (system, *CASES[case])
        expected = {p.name: p.read_bytes() for p in (fixtures / case).iterdir()}
        require(locks[key] == expected["build.lock"], "fixture lock mismatch")
        nars = tuple(app.results.NAMES[n] for n in app.results.NODES[key[1:]])
        saved = work / (case + ".nxsrc")
        saved.write_bytes(projects[key])
        source = work / (case + ".nith")
        source.write_bytes(b"# private-comment\n" + expected["options.nith"])
        lock = fixtures / case / "build.lock"
        flags = ["--build-only", "--require-build-lock", lock, "--cache", cache]
        target = work / ("result-" + case)
        if args.offline:
            flags.extend(("--reuse-from", fixtures / case))
        if args.tcg:
            flags.append("--tcg")
        reused = set(nars) if args.offline else set(nars) & {"xxd-include.nar"} if case != "header" else set()
        count = 2 * (len(nars) - len(reused))
        plan = cli("--try", saved, *flags, "--plan")
        tail = f"{count} disposable build VMs, no activation or session\n".encode()
        require(plan.stdout.endswith(tail) and not plan.stderr, "incorrect build-only plan")
        build = cli("--try", saved if args.offline else source, *flags, "--save-results", target,
                    execute=not args.offline)
        check_builds(build.stderr, system, nars, reused)
        launches = [] if args.offline else ["compiler " + engine] + ["builder " + engine] * count
        require(trace.read_text().splitlines() == launches, "unexpected guest roles or emulation")
        require(build.stdout.startswith(plan.stdout) and build.stdout.endswith(
            b"Build verified. No profile activated or session started.\n"), "build differs from plan")
        entry = cache / f"{system}-{case}"
        require(inventory(target) == expected == inventory(entry), "saved results differ from fixture")
        cli("--check", "--results", target, "--require-build-lock", lock)
        replay = work / ("replay-" + case)
        # Exact .nxsrc plus a full cache must work with neither emulator in PATH.
        cached = cli("--try", saved, "--build-only", "--cache", cache, "--save-results", replay)
        check_builds(cached.stderr, system, nars, nars)
        require(inventory(replay) == expected and b"Verified results already cached." in cached.stdout,
                "unexpected cache replay")
        cli("--try", saved, "--build-only", "--save-results", target, refused=b"new results directory")
        require(inventory(target) == expected, "replaced a previous result")
        print("PASS", system, "offline" if args.offline else engine, case, count,
              "build guests, exact files, cache and replay without QEMU", flush=True)

    check = cli("--check", "--cache", cache)
    require(b"Verified 4 of 8" in check.stdout and not any(empty.iterdir()), "cache or empty HOME changed")
    target = work / "should-not-exist"
    project = work / "header.nxsrc"
    base = ["--try", project, "--build-only", "--save-results", target]
    cli(*base, "--require-build-lock", fixtures / "hex/build.lock", refused=b"build lock mismatch")
    cli(*base, "--reuse-from", fixtures / "hex", refused=b"shared")
    damaged = work / "damaged"
    shutil.copytree(fixtures / "header", damaged)
    item = damaged / "xxd-header.nar"
    item.chmod(0o600)
    item.write_bytes(item.read_bytes()[:-1])
    item.chmod(0o400)
    cli(*base, "--reuse-from", damaged, refused=b"nixith-source:")
    require(not target.exists(), "a refused build published results")
    print("PASS incompatible lock, unrelated and damaged results refused before publication")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--arm", action="store_true")
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--offline", action="store_true", help="reuse exact fixtures with no emulator available")
    options = parser.parse_args()
    require(os.getuid() and os.geteuid(), "use an ordinary account")
    with tempfile.TemporaryDirectory(prefix="source-build-only-") as directory:
        exercise(options, Path(directory))
