#!/usr/bin/env python3
"""Check that offline Nixpkgs discovery in one guest leaves its package profile alone."""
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


def exercise(work, profile):
    arch = architectures[profile]
    env = dict(os.environ, HOME=str(work), TMPDIR=str(work), NIXITH_CATALOGS=str(work / "no-registry"))
    for name in ("NIT_NAMES", "NIT", "NIT_TREE", "NIT_OFFLINE", "NITH", "NINIT_TREE", "NIT_METADATA_CACHE",
                 "ARCHIVES", "METADATA", "NIXITH_CLIENT", "NIXITH_ARM_TOOLS", "NIXITH_ARM_PROGRAMS", "NIXITH_ARM_NIT"):
        if name in env:
            env[name] = str(Path(env[name]).absolute())
    for name in ("QEMU", "QEMU_AARCH64"):
        if "/" in env.get(name, ""):
            env[name] = str(Path(env[name]).absolute())
    proc = sp.Popen([root / "preview", profile, "--nixpkgs"], cwd=work, env=env, start_new_session=True,
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(proc)

    def check(cmd):
        return serial.command(cmd, timeout=120)

    def exact(cmd, expected):
        reply = check(cmd)
        require(reply.partition(b"\n")[2].partition(b"__RESULT_0\n")[0] == expected.encode(), reply)

    def unchanged():
        exact("nit list", "ripgrep\t15.2.0\n")
        check("! command -v hello && ! command -v vim && test ! -e /run/report.log")
        verified = check("nit verify")
        require(b"generation 1 verified" in verified, verified)
        check("busybox cmp /profile/nit.lock /tmp/initial.lock && ls /nix/store | busybox cmp /tmp/store -")

    try:
        log = serial.wait(b"nixith> ", timeout=180)
        require(b"NIXITH-TTY ninit " in log and b"Nith system in RAM" in log, log[-1000:])
        serial.wait_boot(timeout=90)
        check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(cat /proc/1/comm)" = ninit')
        check('test "$(ls /sys/class/net)" = lo && ! command -v nix && ! command -v nix-daemon')
        check("busybox cp /profile/nit.lock /tmp/initial.lock && ls /nix/store >/tmp/store")
        unchanged()
        exact("nit discover --limit 1 RiPgReP", f"ripgrep\t{arch}-linux\tcandidate\n")
        exact("nit discover --limit 1 vim", f"vim\t{arch}-linux\tcandidate\n")
        # A candidate outside the signed index must stay unavailable to the ordinary query.
        check("nit search vim >/tmp/signed; test $? = 1 && test ! -s /tmp/signed")
        check("nit discover nixithNoSuchCandidate73041 >/tmp/none; test $? = 1 && test ! -s /tmp/none")
        unchanged()
        check("commands | busybox grep -F 'nit discover'")
        check("nit available >/tmp/choices && nit generations >/tmp/generations")
        # A damaged list must not affect the separately signed package index.
        check("cd /etc/nit && busybox cp nixpkgs.names /tmp/names && echo invalid >>nixpkgs.names")
        check("nit discover vim >/tmp/out; test $? = 2 && test ! -s /tmp/out")
        check("nit available | busybox cmp /tmp/choices -")
        unchanged()
        check("busybox cp /tmp/names nixpkgs.names && busybox cp index.sig /tmp/sig && echo invalid >index.sig")
        exact("nit discover --limit 1 vim", f"vim\t{arch}-linux\tcandidate\n")
        for cmd in ("nit search ripgrep", "nit verify", "nit available"):
            check(cmd + " >/tmp/out; test $? = 2 && test ! -s /tmp/out")
        check("busybox cp /tmp/sig index.sig && cd /")
        check("nit generations | busybox cmp /tmp/generations -")
        unchanged()
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output
                and b"Kernel panic" not in serial.data + output, output[-1000:])
        require(not any(work.iterdir()), list(work.iterdir()))
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2000:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    print(f"PASS Linux 7.4.0 {arch}, offline discovery, signed search separate, no install or profile change")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=architectures, help="preview profile to boot")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith discover ") as tmp:
        exercise(Path(tmp).resolve(), options.profile)
