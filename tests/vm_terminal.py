#!/usr/bin/env python3
"""Edit a real file and exercise the native user terminal tools in a diskless 7.4 VM."""
import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import tempfile

import vm_home
from vm_profile_boot import check_startup
from vm_profile_session import Serial, arm, machine, require, root, unprivileged
from vm_profile_tools import sha
from vm_user_packages import lines, services


SYSTEMS = {"x86_64-linux": b"x86-64", arm.TARGET: b"ARM aarch64"}
NOTE = "NixithOS тест".encode()
PROGRAMS = ("fd", "file", "fzf", "hello", "hyperfine", "jq", "micro", "ripgrep", "tree", "which")


def edit(serial):
    """Wait for the editor's status line, not the echoed shell command."""
    check = serial.command
    check("test ! -e notes.txt")
    serial.send("micro notes.txt")
    serial.wait(b"\n")
    screen = serial.wait(b"notes.txt", timeout=60)
    require(b"\x1b[" in screen, screen)
    serial.p.stdin.write(NOTE + b"\x13\x11")  # Ctrl-S, Ctrl-Q
    serial.p.stdin.flush()
    reply = serial.wait(b"nixith> ", timeout=60)
    require(b"Saved" in reply, reply[-500:])
    check('test "$?" = 0 && test "$(busybox stat -c %u notes.txt)" = 1000')


def session(serial, target, draft, *, restored=False):
    check = serial.command
    arch = target.removesuffix("-linux")
    serial.wait_boot(timeout=90)
    check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(cat /proc/1/comm)" = ninit')
    check('test "$PWD" = /home/demo && test "$(id -u)" = 1000 && test "$(ls /sys/class/net)" = lo')
    check('test ! -w /run/ninitctl && test ! -w /profile/nit.lock && test ! -w /nix/store')
    unprivileged(check("cat /proc/$$/status"))
    worker = services(check, report=True)
    check('personal=/run/user/1000/nit/profile && test ! -e /profile/bin/micro')
    check(f'test "$(busybox head -n1 "$personal/nit.lock" | busybox cut -f4)" = {target}')
    installed = dict(row.split("\t") for row in lines(check, "nit list"))
    require(tuple(installed) == PROGRAMS, installed)
    require(b"generation 2 verified" in check("nit verify", timeout=180), "profile verification failed")
    check('test "$(which micro)" = "$personal/bin/micro"')
    elf = check('file -Lb "$(which micro)"')
    require(b"ELF 64-bit" in elf and SYSTEMS[target] in elf, elf)
    check('test "$(busybox stat -c %u report.log)" = 1000')
    check("micro -version >/tmp/version 2>&1 && busybox cmp /tmp/version report.log")
    require(lines(check, "cat report.log")[0] == "Version: " + installed["micro"], "wrong editor version")
    require(lines(check, "fzf --version")[0].split()[0] == installed["fzf"], "wrong fzf version")
    require(lines(check, "hyperfine --version") == ["hyperfine " + installed["hyperfine"]], "wrong hyperfine")
    require(lines(check, "printf 'first\\nsecond\\n' | fzf --filter=second") == ["second"], "fzf selection")
    check('test "$(hello)" = "Hello, world!" && test "$(jq -n "6 * 7")" = 42')
    check('fd --version && tree --version && rg -q "^ID=nixith$" /etc/os-release')
    if restored:
        check('test -s report-x86.log && test "$(busybox stat -c %u notes.txt)" = 1000')
    else:
        edit(serial)
    require(b"\n" + NOTE + b"\n__RESULT_0\n" in check("cat notes.txt"), "micro lost typed text")
    check("nixith rollback", timeout=180)
    services(check, worker)
    check('! command -v micro && ! command -v fzf && ! svc status report')
    check('busybox cmp "$personal/nit.lock" /profile/nit.lock && test -s notes.txt')
    require(b"generation 1 verified" in check("nit verify", timeout=180), "rollback verification failed")
    require(sha(draft).encode() in check("busybox sha256sum profile.nith"), "draft changed")


def exercise(work, archive, draft, target, tcg, *, store=None, restore=False):
    native_arm = target == arm.TARGET
    binary = shutil.which(arm.local_qemu(root) if native_arm else os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, f"set QEMU for {target}")
    env = dict(os.environ, HOME=str(work), TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")
    env["QEMU_AARCH64" if native_arm else "QEMU"] = str(Path(binary).absolute())
    cmd = [sys.executable, root / "preview", "user", "--system", target, "--archive", archive]
    if store is None:
        cmd += ["--boot-profile", draft]
    elif restore:
        cmd += ["--home", store, "--restore", "1", "--resume-profile", draft]
    else:
        cmd += ["--home", store, "--config", draft]
    if tcg:
        cmd.append("--tcg")
    proc = sp.Popen(cmd, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        log = serial.wait(b"nixith> ", timeout=240)
        manual = store is not None and not restore
        check_startup(log, "manual" if manual else "happy")
        arch = target.removesuffix("-linux")
        if store is None:
            accel = machine(proc.pid, tcg, arch)
        else:
            vm_home.machine(proc, arch, store, tcg, config=draft)
            accel = "home"
            serial.command('test -c /dev/vport0p1 && test ! -w /dev/vport0p1')
        if manual:
            serial.command("! command -v micro && nixith apply", timeout=180)
        session(serial, target, draft, restored=restore)
        if manual:
            serial.command("busybox mv report.log report-x86.log && home save", timeout=90)
            require(not os.path.lexists(store), "snapshot was published early")
        serial.send("exit" if restore else "off")
        output, _ = proc.communicate(timeout=90)
        require(b"ninit: console failed" not in output and b"ninit: logout failed" not in output, output[-1200:])
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in serial.data + output,
                output[-1200:])
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    require(not any(work.iterdir()), "unexpected host files")
    print(f"PASS {accel} {target} ten native tools, micro UTF-8 save and quit, fzf filter, rollback, shutdown",
          flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--system", choices=SYSTEMS, help="test only this system (default: both)")
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--transfer", action="store_true", help="save the editor file on x86-64 and reopen on ARM64")
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    if opt.transfer and opt.system:
        parser.error("--transfer needs both architectures")
    archive = opt.archive.absolute()
    draft = root / "configs/user/terminal.nith"
    before = sha(archive), sha(draft)
    with tempfile.TemporaryDirectory(prefix="nixith terminal ") as tmp:
        work = Path(tmp).resolve() / "empty"
        work.mkdir()
        store = work.parent / "saved files" if opt.transfer else None
        for target in ([opt.system] if opt.system else SYSTEMS):
            restore = opt.transfer and target == arm.TARGET
            if restore:
                saved = vm_home.snapshot(store)
            exercise(work, archive, draft, target, opt.tcg, store=store, restore=restore)
            require((sha(archive), sha(draft)) == before, "archive or draft changed")
            if restore:
                require(vm_home.snapshot(store) == saved, "restoring a file changed the host snapshot")
                print("PASS micro UTF-8 note saved on x86-64, resumed on ARM64, clean exit")
