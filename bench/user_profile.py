#!/usr/bin/env python3
"""Compare the local and portable personal profile on the same x86-64 KVM guest.

Host timings include the launcher through the first console prompt, then each
command through the return of its prompt. Guest uptime is reported separately.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import statistics
import subprocess as sp
import sys
import tempfile
import time
import zipfile

from launch import Serial, local_tools, preview, require, root, sha

sys.path.insert(0, str(root / "tests"))
from vm_user import machine, unprivileged  # noqa: E402

bundle = Path(os.environ.get("PROFILE_DEMO", root / "build/nixith-profile-7.4-r2.pyz")).absolute()
layer = Path(os.environ.get("NIXITH_PROFILE_X86", root / "build/user-profile-x86")).absolute()
target = "x86_64-linux"
metrics = ("launch_s", "guest_s", "plan_s", "apply_s", "rollback_s")


def fingerprints():
    """Compare every image used here, excluding the optional home channel."""
    base = root / "build/user"
    parts = {"bzImage": base / "bzImage", "initrd": base / "initrd", "nit.lock": base / "nit.lock",
             "profile.cpio": layer / "profile.cpio"}
    digests = {name: sha(path) for name, path in parts.items()}
    with zipfile.ZipFile(bundle) as archive:
        for name, digest in digests.items():
            with archive.open(f"{target}/{name}") as source:
                require(hashlib.file_digest(source, "sha256").hexdigest() == digest,
                        f"local and portable {name} differ")
    return {"bundle": sha(bundle), "sha256": digests}


def worker(serial, report=False):
    data = serial.command("svc snapshot")
    process = re.search(rb"^worker\tup\t(\d+)\t", data, re.M)
    require(process and int(process[1]) > 1, data)
    require(bool(re.search(rb"^report\tup\t", data, re.M)) == report, data)
    return process[1]


def exercise(work, env, mode, pair):
    command = [preview, "user", "--packages"] if mode == "local" else [sys.executable, "-I", bundle]
    results = {"pair": pair, "mode": mode}
    start = time.monotonic()
    process = sp.Popen(command, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                       stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(process)

    def measure(action):
        start = time.monotonic()
        reply = serial.command("nixith " + action + ("" if action == "rollback" else " demo"))
        results[action + "_s"] = round(time.monotonic() - start, 6)
        return reply

    try:
        log = serial.wait(b"nixith> ", 90)
        results["launch_s"] = round(time.monotonic() - start, 6)
        marker = re.search(rb"NIXITH-TTY ninit ([0-9.]+)", log)
        require(marker and b"UID 1000" in log, log[-1000:])
        results["guest_s"] = float(marker[1])
        require(machine(process.pid, False, "x86_64") == "KVM", "KVM required")
        args = Path(f"/proc/{process.pid}/cmdline").read_bytes().split(b"\0")
        for flag, value in ((b"-m", b"640"), (b"-smp", b"2")):
            require(args.count(flag) == 1 and args[args.index(flag) + 1] == value, flag)
        serial.wait_boot()
        serial.command('test "$(uname -mr)" = "7.4.0 x86_64" && test "$(cat /proc/1/comm)" = ninit')
        serial.command('test "$(ls /sys/class/net)" = lo && test ! -e /dev/vport0p1 && ! command -v home')
        serial.command('test "$(id -un)" = demo && test "$(nixith source)" = /home/demo/profile.nith')
        unprivileged(serial.command("cat /proc/$$/status"))
        initial = worker(serial)
        plan = measure("plan")
        require(b"+ jq" in plan and b"start report" in plan, plan)
        serial.command("test ! -e report.log && ! command -v jq")
        require(b"start report" in measure("apply"), "report did not start")
        serial.command('test "$(cat report.log)" = 42 && test "$(wc -l <report.log)" = 1')
        require(b"jq\t" in serial.command("nit list"), "jq not active")
        require(worker(serial, True) == initial, "worker restarted on apply")
        measure("rollback")
        serial.command("! command -v jq && ! svc status report")
        require(worker(serial) == initial, "worker restarted on rollback")
        serial.send("off")
        output, _ = process.communicate(timeout=20)
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in serial.data + output,
                "unclean shutdown")
        require(not any(work.iterdir()), "unexpected files on the host")
        return results
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)


def compare(work, count):
    local_tools()
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(qemu and os.uname().machine == "x86_64" and os.access("/dev/kvm", os.R_OK | os.W_OK),
            "this comparison needs QEMU x86-64 and KVM")
    env = dict(HOME=str(work), TMPDIR=str(work), PATH=str(Path(sys.executable).parent),
               QEMU=str(Path(qemu).absolute()), NIXITH_PROFILE_X86=str(layer), PYTHONDONTWRITEBYTECODE="1")
    version = sp.check_output([qemu, "--version"], text=True).splitlines()[0]
    inputs = fingerprints()
    report = {"start_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "target": target, "kernel": "7.4.0", "accel": "kvm", "memory_mib": 640, "vcpus": 2,
              "qemu": version, "python": sys.version.split()[0], **inputs, "trials": []}
    modes = ["local", "portable"]
    for pair in range(1, count + 1):
        for mode in modes:
            result = exercise(work, env, mode, pair)
            report["trials"].append(result)
            print(result, flush=True)
        modes.reverse()
    require(fingerprints() == inputs, "inputs changed during measurement")
    for mode in modes:
        rows = [trial for trial in report["trials"] if trial["mode"] == mode]
        print(mode, "medians", {key: round(statistics.median(r[key] for r in rows), 6) for key in metrics})
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="a new report path")
    parser.add_argument("--pairs", type=int, default=6)
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid() or not 1 <= options.pairs <= 100 or os.path.lexists(options.output):
        parser.error("use a regular user, a fresh output file and 1 to 100 pairs")
    with tempfile.TemporaryDirectory(prefix="nixith-profile-") as tmp:
        report = compare(Path(tmp).resolve(), options.pairs)
    with options.output.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
