#!/usr/bin/env python3
"""Compare preview system and the self-contained demo with identical initramfs bytes."""
import argparse
from datetime import datetime, timezone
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

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
from guest import Serial  # noqa: E402
from launcher import local_tools  # noqa: E402
from vm_runtime import sha  # noqa: E402

preview = root / "preview"
bundle = root / "build/nixith-system-7.4.pyz"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def exercise(work, env, mode, digest):
    command = [preview, mode]
    start = time.monotonic()
    process = sp.Popen(command, env=env, cwd=work, start_new_session=True, stdin=sp.PIPE,
                       stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(process)
    try:
        log = serial.wait(b"nixith> ", 90)
        tty = time.monotonic() - start
        marker = re.search(rb"NIXITH-TTY ninit ([0-9.]+)", log)
        require(marker and b"Nith system in RAM" in log, log[-1000:])
        if mode == "system":
            require(b"initrd " + digest.encode() + b"\n" in log, "different live system image")
        else:
            require(b"Building temporary guest" not in log, "demo unexpectedly rebuilt the guest")
        serial.wait_boot()
        serial.command('test "$(uname -r)" = "7.4.0" && test "$(ls /sys/class/net)" = lo')
        serial.command('test "$(cat /proc/1/comm)" = ninit && test ! -e /dev/vport0p1')
        serial.command("nixith apply demo")
        serial.command('test "$(cat /run/report.log)" = 42')
        serial.command("nixith rollback")
        serial.command("! command -v jq")
        serial.send("off")
        output, _ = process.communicate(timeout=20)
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in output,
                "unclean shutdown")
        require(not list(work.iterdir()), "unexpected temporary files")
        return {"mode": mode, "launch_s": round(tty, 5), "guest_s": float(marker[1])}
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=10)


def compare(work, count):
    local_tools()
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(qemu and os.access("/dev/kvm", os.R_OK | os.W_OK) and os.uname().machine == "x86_64",
            "this comparison needs QEMU x86-64 and KVM")
    env = {**os.environ, "QEMU": str(Path(qemu).absolute()), "TMPDIR": str(work)}
    for name in ("NIT", "NITH", "ARCHIVES", "NIT_METADATA_CACHE", "NIT_TREE", "NINIT_TREE"):
        if name in env:
            env[name] = str(Path(env[name]).absolute())
    # Only the existing offline example should be needed by the fast path.
    empty = str(work / "absent")
    demo_env = {**env, **{k: empty for k in ("ARCHIVES", "METADATA", "NIT", "NITH", "NIXITH_CLIENT",
                                              "NIT_TREE", "NINIT_TREE", "BUSYBOX", "KERNEL",
                                              "MODULES", "NIXITH_SET", "NIT_OFFLINE")}}
    with zipfile.ZipFile(bundle) as archive:
        manifest = json.loads(archive.read("generation.json"))
    checked = sp.check_output([preview, "demo", "--check"], cwd=work, env=demo_env, timeout=30)
    require(manifest["kernel"] == "7.4.0" and manifest["initrd"].encode() in checked, "wrong demo")
    report = {"start_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "kernel": manifest["kernel"], "initrd": manifest["initrd"],
              "bundle": sha(bundle), "accel": "kvm", "memory_mib": 640, "vcpus": 2,
              "qemu": sp.check_output([qemu, "--version"], text=True).splitlines()[0], "trials": []}
    modes = ["demo", "system"]
    for i in range(count):
        for mode in modes:
            result = exercise(work, demo_env if mode == "demo" else env, mode, report["initrd"])
            report["trials"].append(result)
            print(i + 1, result, flush=True)
        modes.reverse()
    require(report["bundle"] == sha(bundle), "demo changed during measurement")
    for mode in modes:
        times = [trial["launch_s"] for trial in report["trials"] if trial["mode"] == mode]
        print(mode, "median", statistics.median(times), "range", min(times), max(times))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="a new report path")
    parser.add_argument("--pairs", type=int, default=6)
    args = parser.parse_args()
    if not os.getuid() or not 1 <= args.pairs <= 100 or os.path.lexists(args.output):
        parser.error("use a regular user, a fresh output file and 1 to 100 pairs")
    with tempfile.TemporaryDirectory() as tmp:
        report = compare(Path(tmp).resolve(), args.pairs)
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
