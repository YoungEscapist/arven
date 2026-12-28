#!/usr/bin/env python3
"""Verify one dual-platform report archive and boot its default and explicit targets."""
import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import tempfile

from boot import Serial
import arm64_runtime


root = Path(__file__).resolve().parents[1]
consoles = {"x86_64": "/dev/ttyS0", "aarch64": "/dev/ttyAMA0"}


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def boot(command, work, env, arch, tcg, optional, memory):
    native = arch == os.uname().machine
    if arch == "aarch64":
        variable, emulator = "QEMU_AARCH64", arm64_runtime.local_qemu(root)
    else:
        variable, emulator = "QEMU", os.environ.get("QEMU", "qemu-system-x86_64")
    path = shutil.which(emulator)
    require(path, f"set {variable} to the local emulator")
    flags = [] if native else ["--system", arch + "-linux"]
    if tcg:
        flags.append("--tcg")
    if memory:
        flags.extend(["--memory", str(memory)])
    proc = sp.Popen([*command, *flags], cwd=work, env={**env, variable: str(Path(path).absolute())},
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        log = serial.wait(b"nixith> ", timeout=240)
        require(b"NIXITH-TTY ninit " in log, log[-1000:])
        serial.wait_boot(timeout=90)
        args = Path(f"/proc/{proc.pid}/cmdline").read_bytes().split(b"\0")
        kvm = native and not tcg and os.access("/dev/kvm", os.R_OK | os.W_OK)
        require(args[args.index(b"-accel") + 1] == (b"kvm" if kvm else b"tcg"), args)
        require(args[args.index(b"-m") + 1] == str(memory or 640).encode(), args)
        require(args[args.index(b"-nic") + 1] == b"none" and b"-nodefaults" in args, args)
        require(not set(args).intersection({b"-netdev", b"-drive", b"-blockdev", b"-device",
                                            b"-hda", b"-cdrom", b"-fsdev", b"-virtfs"}), args)
        check = serial.command
        check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(tty)" = {consoles[arch]}')
        check('test "$(hostname)" = nixith-arm64 && test "$(cat /proc/1/comm)" = ninit')
        check('test "$(ls /sys/class/net)" = lo && ! ls /sys/block | busybox grep -Ev "^(ram|loop|zram)[0-9]+$"')
        check("test ! -e /dev/vport0p1 && test ! -e /etc/nixith/source")
        check("! command -v nix && ! command -v nix-store && ! command -v nix-daemon")
        check(f'test "$(head -n1 /profile/nit.lock | cut -f4)" = {arch}-linux')
        check('test "$(nit available | cut -f1)" = "$(printf \'hello\\nripgrep\')"')
        if optional:
            check("! command -v hello && test ! -f /run/report.log")
            check("nit install hello", timeout=120)
            check('test "$(hello)" = "Hello, world!"')
            verified = check("nit verify", timeout=120)
            require(b"generation 2 verified, 9 store paths" in verified, verified)
            check("nit rollback", timeout=120)
            check("! command -v hello")
            verified = check("nit verify", timeout=120)
            require(b"generation 1 verified, 8 store paths" in verified, verified)
        else:
            status = check("svc status report")
            require(b"State: started" in status, status)
            check('test "$(hello)" = "Hello, world!" && test "$(cat /run/report.log)" = "Hello, world!"')
            verified = check("nit verify", timeout=120)
            require(b"generation 1 verified, 9 store paths" in verified, verified)
        require(not any(work.iterdir()), list(work.iterdir()))
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output
                and b"Kernel panic" not in serial.data + output, output[-1000:])
        require(not any(work.iterdir()), list(work.iterdir()))
    except BaseException:
        sys.stderr.buffer.write(serial.data[-1800:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    print("PASS", "default" if native else "--system", arch + "-linux", "KVM" if kvm else "TCG",
          "Linux 7.4.0 ninit", "install and rollback" if optional else "hello and report", "no host files", flush=True)


def exercise(bundle, folder, tcg, optional, memory):
    native = os.uname().machine
    require(native in consoles, f"unsupported host for the default-target test: {native}")
    work = folder / "empty"
    work.mkdir()
    tools = folder / "bin"
    env = {"HOME": str(work), "TMPDIR": str(work), "PATH": str(tools)}
    command = [sys.executable, "-I", bundle]
    info = sp.run([*command, "--check"], cwd=work, env=env, stdin=sp.DEVNULL,
                  capture_output=True, timeout=120)
    require(info.returncode == 0 and all(token in info.stdout for token in
            (b"x86_64-linux", b"aarch64-linux", b"7.4.0")), (info.stdout, info.stderr))
    require(not any(work.iterdir()), list(work.iterdir()))
    # The local ARM64 emulator's shell wrapper uses dirname. Neither emulator
    # nor Nix is on the launcher's PATH, so only the selected override works.
    tools.mkdir()
    dirname = shutil.which("dirname")
    if dirname:
        (tools / "dirname").symlink_to(Path(dirname).absolute())
    other, = consoles.keys() - {native}
    for arch in (native, other):
        boot(command, work, env, arch, tcg, optional, memory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--tcg", action="store_true", help="force CPU emulation for both platforms")
    parser.add_argument("--optional", action="store_true", help="test configs/arm64/system.nith and install hello")
    parser.add_argument("--memory", type=int, help="override guest RAM in MiB")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith universal ") as tmp:
        exercise(options.bundle.absolute(), Path(tmp).resolve(), options.tcg, options.optional, options.memory)
