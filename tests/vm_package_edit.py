#!/usr/bin/env python3
"""Edit a Nith package selection without changing the running guest until apply."""
import argparse
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile

from boot import Serial


root = Path(__file__).resolve().parents[1]
architectures = {"system": "x86_64", "arm64": "aarch64"}


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def exercise(work, profile, config):
    arch = architectures[profile]
    env = dict(os.environ, HOME=str(work), TMPDIR=str(work))
    for name in ("NIT", "NIT_TREE", "NIT_OFFLINE", "NITH", "NINIT_TREE", "NIT_METADATA_CACHE",
                 "ARCHIVES", "METADATA", "NIXITH_CLIENT", "NIXITH_ARM_TOOLS", "NIXITH_ARM_PROGRAMS",
                 "NIXITH_ARM_NIT", "NIXITH_CATALOGS", "NIT_INDEX", "NIT_PUBKEY", "NIT_SIGNATURE"):
        if name in env:
            env[name] = str(Path(env[name]).absolute())
    for name in ("QEMU", "QEMU_AARCH64"):
        if "/" in env.get(name, ""):
            env[name] = str(Path(env[name]).absolute())
    cmd = [root / "preview", profile]
    if profile == "arm64":
        cmd.append("--rebuild")
    if config:
        cmd.extend(["--config", config])
    source = config or root / "configs" / ("arm64" if profile == "arm64" else "console") / "system.nith"
    before = source.read_bytes()
    proc = sp.Popen(cmd, cwd=work, env=env, start_new_session=True,
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(proc)

    def check(cmd):
        return serial.command(cmd, timeout=120)

    def packages(cmd, hello):
        reply = check(cmd)
        rows = reply.partition(b"\n")[2].partition(b"__RESULT_0\n")[0].splitlines()
        names = [row.split(b"\t", 1)[0] for row in rows]
        require(names == ([b"hello", b"ripgrep"] if hello else [b"ripgrep"]), reply)

    def active(hello):
        packages("nit list", hello)
        check('test "$(hello)" = "Hello, world!"' if hello else "! command -v hello && test ! -e /profile/bin/hello")
        check("nit verify")
        check('test "$(cat /proc/1/comm)" = ninit && test "$(tty)" = "$console"')
        check("rg -q '^ID=nixith$' /etc/os-release")

    def snapshot():
        check('busybox cp "$src" /tmp/source && nit generations >/tmp/generations')
        check("busybox cp /profile/nit.lock /tmp/active && ls /nix/store >/tmp/store")

    def unchanged(*, source=True):
        if source:
            check('busybox cmp "$src" /tmp/source')
        check("nit generations | busybox cmp /tmp/generations -")
        check("busybox cmp /profile/nit.lock /tmp/active && ls /nix/store | busybox cmp /tmp/store -")
        check("busybox cmp catalog.lock /tmp/pins && test ! -e /run/nith/transaction")

    def edit(action, hello):
        snapshot()
        check("nixith " + action + " hello")
        unchanged(source=False)
        check('! busybox cmp -s "$src" /tmp/source')
        check('busybox grep -Fxq "# keep packages [hello] optional [ripgrep]" "$src"')
        # Compile the draft independently of the active profile. After removal
        # hello must remain available as an optional request in the same file.
        check('nith system "$src" /tmp/' + action)
        packages(f"nit list --lock /tmp/{action}/nit.lock", hello)
        check('nith requests --with-system "$src" | busybox grep -vx hello | busybox cmp /tmp/others -')
        check('nith requests --with-system "$src" | busybox grep -Fxq hello')
        check('busybox cp "$src" /tmp/source')
        check("nixith " + action + " hello")
        unchanged()
        check("nixith plan")
        unchanged()
        active(not hello)
        check("nixith apply")
        active(hello)

    try:
        log = serial.wait(b"nixith> ", timeout=180)
        require(b"NIXITH-TTY ninit " in log and b"Nith system in RAM" in log, log[-1000:])
        serial.wait_boot(timeout=90)
        check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(ls /sys/class/net)" = lo')
        check('console=$(tty); src=$(nixith source) && cd /etc/nixith/source && test "$src" = "$PWD/system.nith"')
        check('busybox cp catalog.lock /tmp/pins && echo "# keep packages [hello] optional [ripgrep]" >>"$src"')
        check('nith requests --with-system "$src" | busybox grep -vx hello >/tmp/others')
        active(False)
        snapshot()
        # The only active program cannot be removed, and bad input must not
        # change any bytes even when another perfectly valid argument exists.
        for args in ("remove ripgrep", "add", "remove", "add nixithMissing9381", "add bad.name", "remove ../hello"):
            check("! nixith " + args)
            unchanged()
        check('busybox mv "$src" /tmp/real && busybox ln -s /tmp/real "$src"')
        check('! nixith add hello && test "$(busybox readlink "$src")" = /tmp/real')
        unchanged()
        check('busybox rm "$src" && busybox mv /tmp/real "$src"')
        edit("add", True)
        snapshot()
        # Even with hello present, verify-package still needs ripgrep.
        check("! nixith remove ripgrep")
        unchanged()
        edit("remove", False)
        check("nixith rollback")
        active(True)
        check("busybox cmp /profile/nit.lock /tmp/add/nit.lock && busybox cmp catalog.lock /tmp/pins")
        serial.wait_boot(timeout=90)
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output
                and b"Kernel panic" not in serial.data + output, output[-1000:])
        require(source.read_bytes() == before and not any(work.iterdir()), "unexpected host changes")
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2200:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    print(f"PASS Linux 7.4.0 {arch} package edits, rejected changes, plan, apply, removal and rollback")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=architectures)
    parser.add_argument("--config", type=Path, help="personal project with ripgrep and optional hello")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith package edit ") as tmp:
        exercise(Path(tmp).resolve(), options.profile, options.config.absolute() if options.config else None)
