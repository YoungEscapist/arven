#!/usr/bin/env python3
"""Run the single-file system demo away from its build tree, without Nix or a package cache."""
import argparse
from copy import copy
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import zipfile

from boot import Serial


MEMBERS = {"__main__.py", "vm_runtime.py", "generation.json", "nit.lock", "bzImage", "initrd"}


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def corrupt_lock(bundle, destination):
    """Keep the ZIP valid so the generation hash, not the ZIP CRC, detects the change."""
    with zipfile.ZipFile(bundle) as source, zipfile.ZipFile(destination, "x") as target:
        require(sorted(source.namelist()) == sorted(MEMBERS), source.namelist())
        for member in source.infolist():
            with source.open(member) as data, target.open(copy(member), "w") as out:
                if member.filename == "nit.lock":
                    lock = data.read()
                    require(b"ripgrep\t15.2.0\t" in lock, lock[:200])
                    out.write(lock.replace(b"ripgrep\t15.2.0\t", b"ripgrep\t15.2.1\t", 1))
                else:
                    shutil.copyfileobj(data, out, length=1024 * 1024)


def exercise(work, original, tcg):
    bundle = work / "демо NixithOS.pyz"
    shutil.copyfile(original, bundle)
    env = {"HOME": str(work), "TMPDIR": str(work), "PATH": str(work / "no-tools"),
           "QEMU": str(work / "no-qemu")}
    python = [sys.executable, "-I"]

    def verify(path):
        return sp.run([*python, path, "--check"], cwd=work, env=env, stdin=sp.DEVNULL,
                      capture_output=True, timeout=60)

    initial = bundle.stat()
    result = verify(bundle)
    require(not result.returncode and b"Linux 7.4.0" in result.stdout and b"ninit" in result.stdout,
            (result.returncode, result.stdout, result.stderr))
    corrupted = work / "modified.pyz"
    corrupt_lock(bundle, corrupted)
    rejected = verify(corrupted)
    require(rejected.returncode > 0 and b"hash mismatch: nit.lock" in rejected.stderr
            and b"Traceback" not in rejected.stderr, (rejected.returncode, rejected.stdout, rejected.stderr))
    corrupted.unlink()

    def untouched():
        require(list(work.iterdir()) == [bundle], list(work.iterdir()))
        current = bundle.stat()
        require(os.path.samestat(initial, current) and initial.st_ctime_ns == current.st_ctime_ns,
                "demo changed the portable file")

    untouched()
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(qemu, "set QEMU to a local qemu-system-x86_64 executable")
    env["QEMU"] = str(Path(qemu).absolute())
    software = tcg or os.uname().machine != "x86_64" or not os.access("/dev/kvm", os.R_OK | os.W_OK)
    argv = [*python, bundle]
    if tcg:
        argv.append("--tcg")
    process = sp.Popen(argv, cwd=work, env=env, start_new_session=True,
                       stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(process)

    def check(cmd, *needles):
        reply = serial.command(cmd, timeout=120 if software else 20)
        for text in needles:
            require(text.encode() in reply, (cmd, reply))

    try:
        log = serial.wait(b"nixith> ", timeout=240 if software else 60)
        require(b"NIXITH-TTY ninit " in log and b"Nith system in RAM" in log, log[-1000:])
        untouched()
        # The launcher execs QEMU. Check the actual emulator arguments and
        # verify that both inputs were handed over as memory descriptors.
        args = Path(f"/proc/{process.pid}/cmdline").read_bytes().split(b"\0")
        require(args[args.index(b"-accel") + 1] == (b"tcg" if software else b"kvm"), args)
        require(args[args.index(b"-nic") + 1] == b"none", args)
        for option in (b"-kernel", b"-initrd"):
            require(args[args.index(option) + 1].startswith(b"/proc/self/fd/"), args)
        check('console=$$; test "$(uname -r)" = 7.4.0 && test "$(cat /proc/1/comm)" = ninit')
        check('test "$(ls /sys/class/net)" = lo && ! ls /sys/block | grep -Ev "^(loop|ram|zram)[0-9]+$"')
        check("! command -v nix && ! command -v nix-daemon")
        check("nixith source", "\n/etc/nixith/source/system.nith\n")
        check("commands", "nixith plan demo", "Installed  rg\n", "Offline only")
        check("nixith plan demo", "+ jq", "start report")
        check("! command -v jq && test ! -e /run/report.log")
        check("nixith apply demo", "Package generation 2  Service generation 2")
        check("cat /run/report.log", "\n42\n")
        check("commands", "Installed  jq rg\n")
        check("svc status report", "State: started")
        check("nit verify", "generation 2 verified")
        check("nixith rollback", "Package generation 1  Service generation 1")
        check('test "$console" = "$$" && ! command -v jq')
        check("nit verify", "generation 1 verified")
        check("svc status boot", "State: started")
        serial.send("off")
        output, _ = process.communicate(timeout=90 if software else 18)
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output
                and b"Kernel panic" not in serial.data + output, "unclean shutdown")
        untouched()
    except BaseException:
        print(serial.data[-2200:].decode(errors="replace"))
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=10)
    print("PASS isolated Python, offline check, changed lock rejected, Linux 7.4.0 ninit,"
          " report 42, rollback, unchanged working directory", "TCG" if software else "KVM")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--tcg", action="store_true", help="force software emulation")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="автономная ВМ ") as temporary:
        exercise(Path(temporary).resolve(), options.bundle, options.tcg)
