#!/usr/bin/env python3
"""Exercise a Linux 7.4 user profile with no home channel or persistent state."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import tempfile

from boot import Serial
import arm64_runtime as arm
from vm_user import machine, require, unprivileged


root = Path(__file__).resolve().parents[1]


@contextmanager
def guest(work, target="x86_64-linux", *, tcg=False, archive=None, layer=None, config=None):
    arch = target.removesuffix("-linux")
    native = target == arm.TARGET
    qemu = shutil.which(arm.local_qemu(root) if native else os.environ.get("QEMU", "qemu-system-x86_64"))
    require(qemu, f"set QEMU for {target}")
    env = dict(os.environ, HOME=str(work), TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")
    if archive:
        tools = work.parent / "tools"
        tools.mkdir(exist_ok=True)
        if native and not (tools / "dirname").exists() and (dirname := shutil.which("dirname")):
            (tools / "dirname").symlink_to(Path(dirname).absolute())
        env = dict(HOME=str(work), TMPDIR=str(work), PATH=str(tools))
        cmd = [sys.executable, "-I", archive]
    else:
        cmd = [sys.executable, root / "preview", "user", "--packages"]
    if layer:
        env["NIXITH_PROFILE_ARM" if native else "NIXITH_PROFILE_X86"] = str(layer)
    env["QEMU_AARCH64" if native else "QEMU"] = str(Path(qemu).absolute())
    cmd += ["--system", target]
    if tcg:
        cmd.append("--tcg")
    if config is not None:
        cmd += ["--config", config]
    proc = sp.Popen(cmd, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        log = serial.wait(b"nixith> ", timeout=180)
        require(b"NIXITH-INIT ninit " in log and b"UID 1000" in log, log[-1000:])
        if config is not None:
            args = Path(f"/proc/{proc.pid}/cmdline").read_bytes()
            require(os.fsencode(config) not in args, "host draft path given to QEMU")
        accel = machine(proc.pid, tcg, arch)
        serial.wait_boot(timeout=90)

        def check(command, *expected):
            response = serial.command(command, timeout=150)
            for part in expected:
                require(part.encode() in response, (part, response))
            return response

        check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(id -u)" = 1000')
        check("test ! -e /dev/vport0p1 && test ! -e /etc/nixith/home.seed && test ! -e /bin/home")
        check('test "$(ls /sys/class/net)" = lo && ! command -v home')
        check("test ! -w /run/ninitctl && test ! -w /profile/nit.lock && test ! -w /nix/store")
        check('test "$HOME" = /home/demo && test "$PWD" = "$HOME"')
        check('test "$(nixith source)" = "$HOME/profile.nith"')
        unprivileged(check("cat /proc/$$/status"))
        yield check
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in serial.data + output,
                output[-1200:])
        require(not any(work.iterdir()), "unexpected files on the host")
        print(f"PASS {accel} {arch} personal packages without home transport, clean shutdown")
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)


def exercise(check):
    check("commands", "nixith edit", "nit available", "nixith rollback", "cat report.log")
    check("! commands | grep -E 'home save|svc apply|nit install'")
    check("nixith status", "Package generation 1  Service generation 1", "ripgrep", "worker")
    check('test "$(cat /proc/1/comm)" = ninit && test "$(busybox readlink /profile)" = profiles/1')
    check("busybox cp /profile/nit.lock /tmp/base && busybox cp profile.nith /tmp/draft")
    check('busybox awk \'$2~/^\\/run\\/user\\/1000\\/nit\\/(nix|\\.nit-offline)$/ && $4~/^ro,/ { n++ } END { exit n!=2 }\' /proc/mounts')
    check("! nit install jq", "managed project")
    check("! nixith remove hello", "boot profile")
    check("! nixith add unavailable")
    check("busybox cmp /tmp/draft profile.nith && ! command -v jq")
    check("nixith plan demo", "+ jq", "start report")
    check("test ! -e report.log && ! command -v jq")
    check("nixith apply demo", "start report")
    check("nixith apply demo", "generation 2 unchanged")
    check('test "$(cat report.log)" = 42 && test "$(wc -l <report.log)" = 1')
    check("busybox cmp /tmp/draft profile.nith && jq --version")
    check("nixith rollback")
    check("! command -v jq && ! svc status report")
    check("nixith add fd jq tree")
    check("nixith plan", "+ fd", "+ jq", "+ tree")
    check("nixith apply")
    check("fd --version && jq --version && tree --version")
    check("nit list", "fd\t", "hello\t", "jq\t", "ripgrep\t", "tree\t")
    check("nit verify", "verified, 16 store paths")
    check("nixith remove tree fd && nixith apply")
    check("! command -v tree && ! command -v fd && jq --version")
    check("nixith rollback")
    check("fd --version && tree --version && jq --version")
    check("busybox cmp /profile/nit.lock /tmp/base && test ! -e /profile/bin/jq")
    check("nixith recover", "no pending change")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--system", choices=("x86_64-linux", arm.TARGET), default="x86_64-linux")
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--archive", type=Path)
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith profile ") as tmp:
        work = Path(tmp).resolve() / "empty"
        work.mkdir()
        with guest(work, opt.system, tcg=opt.tcg, archive=opt.archive.absolute() if opt.archive else None) as check:
            exercise(check)
