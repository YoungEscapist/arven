#!/usr/bin/env python3
"""Boot the read-only x86_64 GPT lab through OVMF and GRUB without direct kernel loading."""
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


def check_machine(pid, directory, tcg):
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
    for i, flag in enumerate(args):
        if flag == b"-device":
            model = args[i + 1].split(b",")[0]
            require(not any(part in model for part in (b"net", b"9p", b"vhost-user-fs", b"virtserialport")), model)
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


def environment(directory, work):
    binary = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, "set QEMU to a local qemu-system-x86_64 executable")
    return dict(HOME=str(work), TMPDIR=str(work), PATH=str(work / "absent"),
                PYTHONDONTWRITEBYTECODE="1", NIXITH_UEFI=str(directory),
                QEMU=str(Path(binary).absolute()))


def refuse(directory, work, tcg):
    before = snapshot(directory)
    env = environment(directory, work)
    with ExitStack() as stack:
        inputs = vm.load(directory, stack)
        args = vm.command(inputs, tcg=tcg)
        args[0] = env["QEMU"]
        # Keep the virtio disk serial intact. Only omit the system serial.
        index = args.index("-smbios")
        require(args[index + 1] == "type=1,serial=" + vm.SERIAL, args)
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


def exercise(directory, work, tcg):
    before = snapshot(directory)
    env = environment(directory, work)
    binary = env.pop("QEMU")  # --check must work without the emulator on PATH or in the environment.
    command = [sys.executable, root / "preview", "uefi"]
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

    def check(cmd):
        return serial.command(cmd, timeout=180)

    try:
        log = serial.wait(b"nixith> ", timeout=300)
        require(b"NIXITH-UEFI" in log and b"NIXITH-TTY ninit " in log, log[-1600:])
        serial.wait_boot(timeout=90)
        accel = check_machine(proc.pid, directory, tcg)
        check('test "$(uname -mr)" = "7.4.0 x86_64" && test "$(cat /proc/1/comm)" = ninit')
        check('test "$(cat /sys/firmware/efi/fw_platform_size)" = 64')
        check("busybox grep -Eq '(^| )nixith[.]efi=1( |$)' /proc/cmdline")
        check('test "$(ls /sys/class/net)" = lo && test ! -e /dev/vport0p1')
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
    print("PASS", accel, "OVMF and GRUB from read-only GPT, private VARS, Linux 7.4.0 ninit,"
          " report 42, rollback, unchanged firmware and disk hashes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tcg", action="store_true", help="force CPU emulation")
    parser.add_argument("--refuse-only", action="store_true", help="only test the missing SMBIOS serial")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith UEFI ") as tmp:
        directory, work = options.directory.absolute(), Path(tmp).resolve()
        refuse(directory, work, options.tcg)
        if not options.refuse_only:
            exercise(directory, work, options.tcg)
