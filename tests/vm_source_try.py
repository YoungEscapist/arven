#!/usr/bin/env python3
"""Build a Source Lab choice, exercise its RAM profile and compare the saved results."""
import argparse
import os
from pathlib import Path
import signal
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

from boot import Serial
import arm64_runtime as arm
import source_console_results as results
from vm_source_builder import environment
from vm_universal import require

CASES = {
    "array": ("variant", "on"),
    "hex": ("variant", "off"),
    "include": ("component", "off"),
    "header": ("component", "on"),
}
PROMPT = b"source> "
ACTIVE = b"Source Kit  /  verified NARs  /  active in RAM"
C_OUTPUT = (
    b"unsigned char _home_demo_input[] = {\n"
    b"  0x4e, 0x69, 0x78, 0x69, 0x74, 0x68, 0x0a,\n"
    b"};\n"
    b"unsigned int _home_demo_input_len = 7;\n"
)


def check_builds(log, platform, nars, reused):
    expected = []
    for name in nars:
        if name in reused:
            expected.append(f"Reusing verified {name}".encode())
        else:
            expected.extend(f"{platform}  {name}  guest {attempt}/2".encode() for attempt in (1, 2))
    actual = [line for line in log.splitlines()
              if b".nar  guest " in line or line.startswith(b"Reusing verified ")]
    require(actual == expected, (actual, expected))


def session(command, work, platform, case, lock, nars, reused, ephemeral):
    env = environment(work, platform)
    home = work / "home"
    home.mkdir()
    env.update(HOME=str(home), LC_ALL="C")
    proc = sp.Popen(command, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)

    def check(cmd):
        begin = b"\n__NX_TRY_BEGIN__\n"
        success = b"\n__NX_TRY_STATUS_0__\n"
        serial.send(r"printf '\n__NX_TRY_BEGIN__\n'; " + cmd
                    + r"""; printf '\n__NX_TRY_STATUS_%s__\n' "$?" """)
        output = serial.wait(PROMPT, 90)
        require(begin in output and success in output, (cmd, output))
        return output.split(begin, 1)[1].split(success, 1)[0]

    try:
        log = serial.wait(PROMPT, 240)
        lines = [line.strip() for line in log.splitlines()]
        require(ACTIVE in lines and b"NIXITH-SOURCE ready" in lines
                and lines.index(ACTIVE) < lines.index(b"NIXITH-SOURCE ready"), log)
        require(platform.encode() in log and b"Linux 7.4.0" in log, log)
        check_builds(log, platform, nars, reused)
        check('test "$(id -u)" = 1000 && test "$(cat /proc/1/comm)" = ninit')
        check("test -S /run/ninitctl && test ! -w /run/ninitctl")
        check('test "$(busybox ls /sys/class/net)" = lo && test ! -e /dev/vda')

        status = check("nixith status")
        require(b"Package generation 2  Service generation 2" in status.splitlines(), status)
        for cmd in ("nixith build-lock", "nixith build-lock --project received"):
            actual = check(cmd)
            require(actual == lock, (cmd, actual))
        check('worker=$(svc snapshot | busybox awk \'$1=="worker" && $2=="up" {print $3}\')'
              ' && test "$worker" -gt 1')
        check('test "$(hello --greeting=Nixith)" = Nixith')
        for service in ("greet", "convert"):
            status = check(f"svc status {service}")
            require(b"State: started" in status, status)

        if case in ("array", "hex"):
            render = "xxd-render"
        else:
            render = "xxd --include"
        check(f"{render} /home/demo/input /tmp/rendered && busybox cmp /tmp/rendered converted")
        data = b"4e69786974680a" if case == "hex" else C_OUTPUT
        actual = check("""busybox hexdump -ve '1/1 "%02x"' converted""")
        require(actual == data.hex().encode(), (case, actual))
        if case == "header":
            status = check("svc status render-header")
            require(b"State: started" in status, status)
            check("xxd-header /home/demo/input /tmp/header && busybox cmp /tmp/header rendered.h"
                  " && busybox cmp rendered.h converted")
        else:
            check("test ! -e rendered.h && ! command -v xxd-header")

        choice = CASES[case][1]
        if ephemeral:
            refused = check("! keep received")
            require(b"Start Source Lab with --save" in refused, refused)
        else:
            saved = check("keep received")
            require(f"Queued choice {choice}.".encode() in saved, saved)
        require(not (work / "kept.nxsrc").exists(), "project saved before clean shutdown")
        status = check("nixith rollback && nixith status")
        require(b"Package generation 1  Service generation 1" in status.splitlines(), status)
        check("test ! -e converted && test ! -e rendered.h && ! command -v hello"
              " && ! command -v xxd && ! command -v xxd-render && ! command -v xxd-header")
        check("! svc status greet && ! svc status convert && ! svc status render-header")
        check("! nixith build-lock")
        check('test "$(svc snapshot | busybox awk \'$1=="worker" && $2=="up" {print $3}\')" = "$worker"')

        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        shutdown = serial.data[serial.offset:] + output
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in shutdown.splitlines()
                and b"Kernel panic" not in serial.data + output, output[-1500:])
        require((b"Saved one verified source project." in shutdown) != ephemeral, shutdown[-1500:])
        return log
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2500:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)


def exercise(args):
    platform = arm.TARGET if args.arm else "x86_64-linux"
    archive = args.archive.resolve(strict=True)
    fixtures = args.results.resolve(strict=True) / platform
    reuse_from = args.reuse_from.resolve(strict=True) if args.reuse_from else None
    flags = ["--tcg"] if args.tcg else []
    if reuse_from:
        flags.extend(["--reuse-from", str(reuse_from)])
    for case in ([args.case] if args.case else CASES):
        example, choice = CASES[case]
        fixture = fixtures / case
        nars = tuple(results.NAMES[node] for node in results.NODES[example, choice])
        names = {"build.lock", "options.nith", "outputs.tsv", *nars}
        require({path.name for path in fixture.iterdir()} == names, f"invalid fixture {fixture}")
        expected = {name: (fixture / name).read_bytes() for name in names}
        lock = fixture / "build.lock"
        with zipfile.ZipFile(archive) as bundle:
            prefix = f"{platform}/{example}/{choice}"
            project = bundle.read(prefix + ".nxsrc")
            require(bundle.read(prefix + ".lock") == expected["build.lock"], f"wrong lock for {fixture}")

        reused = set()
        if reuse_from:
            if (reuse_from / "build.lock").read_bytes() == expected["build.lock"]:
                reused = set(nars)
            else:
                reused = set(nars).intersection({"xxd-include.nar"})
                require(reused, f"{case} cannot reuse outputs from {reuse_from}")

        with tempfile.TemporaryDirectory(prefix="source-try-") as tmp:
            work = Path(tmp)
            if args.project:
                source, payload = work / "selected.nxsrc", project
            else:
                source = work / "selected.nith"
                payload = expected["options.nith"] + b"\n# Source Lab try smoke test\n"
            source.write_bytes(payload)
            command = [sys.executable, "-I", str(archive), "--try", source.name, *flags]
            allowed = {source.name, "bin", "home"}
            if not args.ephemeral:
                command.extend(["--require-build-lock", str(lock), "--save-results", "results",
                                "--save", "kept.nxsrc"])
                allowed.update(("results", "kept.nxsrc"))
            session(command, work, platform, case, expected["build.lock"], nars, reused, args.ephemeral)

            require({path.name for path in work.iterdir()} == allowed
                    and not any((work / "home").iterdir())
                    and {path.name for path in (work / "bin").iterdir()} <= {"dirname"}, "unexpected host output")
            require(source.read_bytes() == payload and lock.read_bytes() == expected["build.lock"], "input changed")
            if args.ephemeral:
                print("PASS", platform, case, "activation, rollback and no host state", flush=True)
                continue
            saved = work / "kept.nxsrc"
            mode = saved.lstat().st_mode
            require(stat.S_ISREG(mode) and stat.S_IMODE(mode) == 0o600 and saved.read_bytes() == project,
                    "saved project differs from the verified choice")
            destination = work / "results"
            require({path.name for path in destination.iterdir()} == names, "unexpected result files")
            for name in sorted(names):
                actual = destination / name
                require(stat.S_ISREG(actual.lstat().st_mode) and actual.read_bytes() == expected[name],
                        f"{platform}/{case}/{name} differs from the fixture")
        print("PASS", platform, case, "build, activation, rollback, clean shutdown and saved results", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--arm", action="store_true")
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--ephemeral", action="store_true", help="reject keep and leave no host files")
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--reuse-from", type=Path)
    parser.add_argument("--project", action="store_true", help="pass a full verified project to --try")
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary account")
    exercise(parser.parse_args())
