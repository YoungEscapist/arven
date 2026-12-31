#!/usr/bin/env python3
"""Boot a read-only x86_64 lab or personal profile through OVMF and GRUB from GPT."""
import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess as sp
import sys
import tempfile

from boot import Serial
import uefi_runtime as vm


root = Path(__file__).resolve().parents[1]
files = {"disk.raw", "OVMF_CODE.fd", "OVMF_VARS.fd", "manifest.json"}


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def snapshot(directory):
    require({item.name for item in directory.iterdir()} == files, "unexpected UEFI files")
    hashes = {}
    for name in files:
        path = directory / name
        require(not path.is_symlink() and path.is_file(), path)
        with path.open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    with (directory / "disk.raw").open("rb") as disk:
        disk.seek(512)
        require(disk.read(8) == b"EFI PART", "missing GPT header")
    return hashes


def check_machine(pid, directory, tcg, *, user=False):
    proc = Path("/proc") / str(pid)
    args = (proc / "cmdline").read_bytes().split(b"\0")
    if b"-drive" not in args:
        children = (proc / "task" / str(pid) / "children").read_text().split()
        require(len(children) == 1, children)
        proc = Path("/proc") / children[0]
        args = (proc / "cmdline").read_bytes().split(b"\0")
    kvm = not tcg and os.uname().machine == "x86_64" and os.access("/dev/kvm", os.R_OK | os.W_OK)
    require(args[args.index(b"-accel") + 1] == (b"kvm" if kvm else b"tcg"), args)
    require(args.count(b"-nic") == 1 and args[args.index(b"-nic") + 1] == b"none", args)
    require(b"-nodefaults" in args and not set(args).intersection({
        b"-kernel", b"-initrd", b"-append", b"-netdev", b"-net", b"-fsdev", b"-virtfs",
        b"-blockdev", b"-hda", b"-hdb", b"-cdrom", b"-bios"}), args)
    serial = (vm.USER_SERIAL if user else vm.SERIAL).encode()
    require(args.count(b"-smbios") == 1 and args[args.index(b"-smbios") + 1] == b"type=1,serial=" + serial, args)
    devices = [args[i + 1] for i, flag in enumerate(args) if flag == b"-device"]
    require(devices == [b"virtio-blk-pci,drive=lab,bootindex=1,serial=" + serial], devices)
    require(b"-no-user-config" in args and args.count(b"-chardev") == args.count(b"-serial") == 1, args)
    require(args[args.index(b"-chardev") + 1] == b"stdio,id=tty,signal=off"
            and args[args.index(b"-serial") + 1] == b"chardev:tty", args)
    drives = [dict(arg.split(b"=", 1) for arg in args[i + 1].split(b",") if b"=" in arg)
              for i, flag in enumerate(args) if flag == b"-drive"]
    flash = [d for d in drives if d.get(b"if") == b"pflash"]
    disks = [d for d in drives if d.get(b"if") != b"pflash"]
    require(len(flash) == 2 and len(disks) == 1, drives)
    code, nvram = sorted(flash, key=lambda d: d.get(b"unit", b""))
    require(code.get(b"readonly") == disks[0].get(b"readonly") == b"on", drives)
    require(nvram.get(b"readonly", b"off") == b"off" and len({d[b"file"] for d in drives}) == 3, drives)
    require(re.fullmatch(rb"/proc/self/fd/[0-9]+", nvram[b"file"]), drives)
    # QEMU can reopen the inherited descriptor under a different number.
    size = (directory / "OVMF_VARS.fd").stat().st_size
    for fd in (proc / "fd").iterdir():
        try:
            if os.readlink(fd).startswith("/memfd:") and fd.stat().st_size == size:
                break
        except FileNotFoundError:
            continue
    else:
        raise AssertionError("no private in-memory copy of OVMF variables")
    return "KVM" if kvm else "TCG"


def environment(directory, work, *, user=False):
    binary = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, "set QEMU to a local qemu-system-x86_64 executable")
    env = dict(HOME=str(work), TMPDIR=str(work), PATH=str(work / "absent"),
               PYTHONDONTWRITEBYTECODE="1", QEMU=str(Path(binary).absolute()))
    env["NIXITH_USER_UEFI" if user else "NIXITH_UEFI"] = str(directory)
    return env


def refuse(directory, work, tcg, *, user=False):
    before = snapshot(directory)
    env = environment(directory, work, user=user)
    with ExitStack() as stack:
        inputs = vm.load(directory, stack, user=user)
        args = vm.command(inputs, tcg=tcg, user=user)
        args[0] = env["QEMU"]
        # Keep the virtio disk serial intact. Only omit the system serial.
        index = args.index("-smbios")
        serial = vm.USER_SERIAL if user else vm.SERIAL
        require(args[index + 1] == "type=1,serial=" + serial, args)
        require("virtio-blk-pci,drive=lab,bootindex=1,serial=" + serial in args, args)
        del args[index:index + 2]
        result = sp.run(args, cwd=work, env=env, stdin=sp.DEVNULL,
                        stdout=sp.PIPE, stderr=sp.STDOUT, pass_fds=tuple(inputs.values()),
                        timeout=180, start_new_session=True)
    require(snapshot(directory) == before, "refusal changed a published image or firmware input")
    require(not any(work.iterdir()), list(work.iterdir()))
    log = result.stdout
    require(result.returncode == 0 and log.count(b"NIXITH-REFUSED-VM-ONLY") == 1,
            (result.returncode, log[-1600:]))
    for marker in (b"Unknown command", b"NIXITH-UEFI", b"EFI stub:", b"Linux version",
                   b"Kernel panic", b"NIXITH-INIT", b"NIXITH-TTY", b"nixith> "):
        require(marker not in log, (marker, log[-1600:]))
    print("PASS", args[args.index("-accel") + 1].upper(),
          "GRUB halted before Linux without SMBIOS serial, unchanged firmware and disk hashes")


def personal(check):
    from vm_user import unprivileged
    from vm_user_packages import lines, services

    check('test "$(id -un)" = demo && test "$(id -u)" = 1000 && test "$HOME" = /home/demo && test "$PWD" = "$HOME"')
    check('test "$(nixith source)" = /home/demo/profile.nith && test -w profile.nith')
    check("test ! -x /root && ! ls /root && test ! -w /etc && test ! -w /etc/passwd")
    check("test -S /run/ninitctl && test ! -w /run/ninitctl")
    denied = check("! /bin/ninitctl -p /run/ninitctl list")
    require(b"Permission denied" in denied, denied)
    check("test ! -w /profile/nit.lock && test ! -w /etc/nit && test ! -w /nix/store")
    check("test ! -e /etc/nixith/home.seed && ! command -v home && test ! -e /dev/vport0p2")
    check("! command -v jq && test ! -e report.log && test ! -e /run/report.log")
    unprivileged(check("cat /proc/$$/status"))
    worker = services(check)
    unprivileged(check(f"cat /proc/{worker}/status"))
    check("busybox cp profile.nith /tmp/draft && busybox cp /profile/nit.lock /tmp/system.lock")
    check('personal=/run/user/1000/nit/profile && busybox cp "$personal/nit.lock" /tmp/base.lock')

    def verify(active):
        services(check, worker, report=active)
        check('test "$(cat /proc/1/comm)" = ninit && test "$(busybox readlink /profile)" = profiles/1')
        check("busybox cmp /tmp/system.lock /profile/nit.lock && test ! -e /profile/bin/jq && test ! -e /run/report.log")
        check("busybox cmp /tmp/draft profile.nith")
        expected = ["hello", "jq", "ripgrep"] if active else ["hello", "ripgrep"]
        names = [row.split("\t")[0] for row in lines(check, "nit list")]
        require(names == expected, names)
        check("nit verify")
        if active:
            check('test "$(command -v jq)" = "$personal/bin/jq" && test -x "$personal/bin/jq"')
        else:
            check('! command -v jq && busybox cmp /tmp/base.lock "$personal/nit.lock"')

    verify(False)
    if b"\nnames\n" in check("test ! -f /etc/nit/nixpkgs.names || echo names"):
        rows = lines(check, "nit discover --limit 1 file")
        require(rows == ["file\tx86_64-linux\tcandidate"], rows)
        pending = lines(check, "nixith requests")
        require(pending == ["No missing package names."], pending)
    plan = check("nixith plan demo")
    require(b"+ jq" in plan and b"start report" in plan, plan)
    check("! command -v jq && test ! -e report.log")
    check("nixith apply demo")
    check('test "$(cat report.log)" = 42 && test "$(busybox stat -c %u report.log)" = 1000')
    verify(True)
    check("nixith rollback")
    verify(False)
    unprivileged(check(f"cat /proc/{worker}/status"))


def exercise(directory, work, tcg, *, user=False):
    before = snapshot(directory)
    env = environment(directory, work, user=user)
    binary = env.pop("QEMU")  # --check must work without the emulator on PATH or in the environment.
    command = [sys.executable, root / "preview", *(["user", "--uefi"] if user else ["uefi"])]
    info = sp.run([*command, "--check"], cwd=work, env=env, stdin=sp.DEVNULL,
                  capture_output=True, timeout=120)
    require(info.returncode == 0 and b"7.4.0" in info.stdout, (info.stdout, info.stderr))
    require(not any(work.iterdir()), list(work.iterdir()))
    env["QEMU"] = binary
    if tcg:
        command.append("--tcg")
    proc = sp.Popen(command, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)

    def check(cmd, *, timeout=180):
        return serial.command(cmd, timeout=timeout)

    try:
        log = serial.wait(b"nixith> ", timeout=300)
        require(b"NIXITH-UEFI" in log and b"NIXITH-TTY ninit " in log, log[-1600:])
        serial.wait_boot(timeout=90)
        accel = check_machine(proc.pid, directory, tcg, user=user)
        check('test "$(uname -mr)" = "7.4.0 x86_64" && test "$(cat /proc/1/comm)" = ninit')
        check('test "$(cat /sys/firmware/efi/fw_platform_size)" = 64')
        check("busybox grep -Eq '(^| )nixith[.]efi=1( |$)' /proc/cmdline")
        check('test "$(ls /sys/class/net)" = lo && test ! -e /dev/vport0p1')
        if user:
            require(b"UID 1000" in log and b"NIXITH-INIT ninit " in log, log[-1600:])
            personal(check)
        else:
            check("! command -v jq && test ! -e /run/report.log && busybox cp /profile/nit.lock /tmp/initial")
            check("nixith apply demo")
            check('test "$(cat /run/report.log)" = 42 && command -v jq')
            status = check("svc status report")
            require(b"State: started" in status, status)
            check("nit verify")
            check("nixith rollback")
            check("! command -v jq && busybox cmp /tmp/initial /profile/nit.lock")
            check("nit verify")
        serial.wait_boot(timeout=90)
        require(not any(work.iterdir()), list(work.iterdir()))
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output
                and b"Kernel panic" not in serial.data + output, output[-1000:])
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    require(snapshot(directory) == before, "UEFI boot changed a published image or firmware input")
    require(not any(work.iterdir()), list(work.iterdir()))
    mode = "demo UID 1000, stable worker and unchanged system" if user else "lab"
    print("PASS", accel, "OVMF and GRUB from read-only GPT, private VARS, Linux 7.4.0 ninit,",
          mode, "report 42, rollback, unchanged firmware and disk hashes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--user", action="store_true", help="exercise the personal UID 1000 UEFI profile")
    parser.add_argument("--tcg", action="store_true", help="force CPU emulation")
    parser.add_argument("--refuse-only", action="store_true", help="only test the missing SMBIOS serial")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith UEFI ") as tmp:
        directory, work = options.directory.absolute(), Path(tmp).resolve()
        refuse(directory, work, options.tcg, user=options.user)
        if not options.refuse_only:
            exercise(directory, work, options.tcg, user=options.user)
