#!/usr/bin/env python3
"""Boot an isolated AArch64 Linux guest and exercise its native Nith transaction."""
import argparse
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import tempfile
import time

from boot import Serial, limit_clients
import arm64_guest
import arm64_runtime as runtime

root = Path(__file__).resolve().parents[1]


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def exercise(args, folder):
    env = dict(os.environ)
    for name in ("NIXITH_ARM64", "NIXITH_ARM_TOOLS", "NIXITH_ARM_PROGRAMS"):
        if name in env:
            env[name] = str(Path(env[name]).absolute())
    if args.bundle:
        directory = Path(env.get("NIXITH_ARM64", root / "build/arm64"))
        manifest = runtime.validate(directory)
        with ExitStack() as stack:
            meta, fds, _ = arm64_guest.load(args.bundle, stack)
            require(meta == manifest, "portable generation differs from the checked local console")
            seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
            for fd in fds:
                require(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & seals == seals, "unsealed ARM64 payload")
        cmd = [sys.executable, "-I", args.bundle.absolute()]
        env = dict(PATH=env["PATH"], HOME=str(folder), TMPDIR=str(folder),
                   QEMU_AARCH64=runtime.local_qemu(root))
    else:
        cmd = [root / "preview", "arm64"]
    info = sp.check_output([*cmd, "--check"], cwd=folder, env=env, timeout=30)
    require(b"7.4.0" in info and b"aarch64-linux" in info, info)
    if args.tcg:
        cmd.append("--tcg")
    started = time.monotonic()
    proc = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True,
                    env=env, cwd=folder)
    serial = Serial(proc)

    def check(cmd, *needles):
        result = serial.command(cmd, timeout=75)
        for text in needles:
            require(text.encode() in result, (text, result))
        return result

    def stable(generation, paths):
        check('test "$$" = "$console_pid" && test "$(pid console)" = "$console_pid"')
        check('test "$(cat /proc/1/comm)" = ninit && test "$(busybox readlink /proc/1/exe)" = /bin/ninit')
        check("svc status boot", "State: started")
        check("nixith status", f"Package generation {generation}  Service generation {generation}")
        check("nit verify", f"generation {generation} verified, {paths} store paths")
        check("test ! -e /run/nith/transaction")

    try:
        log = serial.wait(b"nixith> ", 75)
        elapsed = time.monotonic() - started
        tty = re.search(rb"NIXITH-TTY ninit ([0-9.]+)", log)
        require(tty and b"Nith system in RAM" in log, log[-1000:])
        serial.wait_boot()
        if args.limited:
            limit_clients(serial)
        check('test "$(uname -m)" = aarch64 && test "$(uname -r)" = 7.4.0')
        check('test "$(hostname)" = nixith-arm64 && test "$(tty)" = /dev/ttyAMA0')
        check('test "$(ls /sys/class/net)" = lo && test -z "$(ls /sys/block)"')
        check('! command -v qemu-aarch64 && ! command -v nix && ! command -v nix-daemon')
        check('console_pid=$$; pid() { svc snapshot | busybox awk -v n="$1" \'$1==n {print $3}\'; }')
        check('cd /etc/nixith/source && test "$(nixith source)" = "$PWD/system.nith"')
        check('nith check system.nith && nith system system.nith /tmp/roundtrip')
        check('busybox cmp /tmp/roundtrip/nit.lock /profile/nit.lock')
        check('busybox diff -r /tmp/roundtrip/services /etc/nixith/services')
        check('test "$(cut -f4 <nit.lock | head -n1)" = aarch64-linux')
        check("commands", "nixith plan demo", "nixith rollback", "Offline only")
        check("nit list", "ripgrep\t15.2.0")
        check("nit available", "hello\tavailable", "ripgrep\tinstalled")
        check("! nit install hello", "managed project")
        check("! nit list --system x86_64-linux --lock nit.lock")
        check("rg -N --color=never '^ID=' /etc/os-release", "\nID=nixith\n")
        check("nixith plan demo", "+ hello", "start report")
        check("! command -v hello && test ! -e /run/report.log")
        stable(1, 8)
        if args.corrupt:
            check('set -- /etc/nit/archives/nar/*.nar.zst; test "$#" = 1 && test -f "$1"')
            check('archive=$1; cp "$archive" /tmp/original && echo changed >>"$archive"')
            check("! nixith apply demo", "restored previous selections")
            check("! command -v hello && test ! -e /run/report.log")
            stable(1, 8)
            check('cp /tmp/original "$archive"')
            print("Rejected damaged optional archive and kept both initial selections")
        check("nixith apply demo", "1 new store paths", "ninit generation 2 active")
        check('test "$(hello)" = "Hello, world!" && test "$(cat /run/report.log)" = "Hello, world!"')
        check("svc status report", "State: started")
        check("nit list", "hello\t2.12.3", "ripgrep\t15.2.0")
        check("nixith apply demo", "generation 2 unchanged")
        check('test "$(wc -l </run/report.log)" = 1')
        stable(2, 9)
        check("nixith plan", "- hello", "stop report")
        check("nixith rollback", "nit generation 1 active", "ninit generation 1 active")
        check('! command -v hello && test -z "$(pid report)"')
        stable(1, 8)
        serial.send("off")
        output, _ = proc.communicate(timeout=20)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output, output[-1000:])
        print(f"Linux 7.4.0 aarch64, PID 1 ninit, ttyAMA0 {tty[1].decode()}s guest, {elapsed:.3f}s host")
        print("Verified 8 → 9 → 8 paths, apply, idempotence, rollback, same console, offline shutdown")
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--limited", action="store_true", help="limit each client to 24 MiB of address space")
    parser.add_argument("--corrupt", action="store_true", help="damage the optional archive in guest RAM first")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        exercise(args, Path(tmp))
