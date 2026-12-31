#!/usr/bin/env python3
"""Boot both halves of the self-contained Nith lab and exercise its offline package workflow."""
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
from vm_universal import consoles, require, root


pool = ("fd", "hello", "jq", "ripgrep", "tree")


def lab(serial, arch):
    def check(cmd):
        return serial.command(cmd, timeout=180)

    def lines(cmd):
        reply = check(cmd)
        return reply.partition(b"\n")[2].partition(b"__RESULT_0\n")[0].decode().splitlines()

    def selection(*installed):
        expected = [name + ("\tinstalled" if name in installed else "\tavailable") for name in pool]
        require(lines("nit available") == expected, expected)
        names = [row.split("\t")[0] for row in lines("nit list")]
        require(names == list(installed), names)

    check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(tty)" = {consoles[arch]}')
    check('test "$(hostname)" = nixith && test "$(cat /proc/1/comm)" = ninit')
    check('test "$(ls /sys/class/net)" = lo && ! ls /sys/block | busybox grep -Ev "^(ram|loop|zram)[0-9]+$"')
    check("test ! -e /dev/vport0p1 && ! command -v nix && ! command -v nix-store && ! command -v nix-daemon")
    check(f'test "$(head -n1 /profile/nit.lock | cut -f4)" = {arch}-linux')
    check('test "$(nixith source)" = /etc/nixith/source/system.nith')
    selection("ripgrep")
    check("busybox cp /profile/nit.lock /tmp/initial.lock && test ! -e /run/report.log")
    candidates = lines("nit discover --limit 1 vim")
    require(candidates == [f"vim\t{arch}-linux\tcandidate"], candidates)
    check("nixith add hello fd tree jq")
    check("nixith plan")
    check("! command -v hello && busybox cmp /tmp/initial.lock /profile/nit.lock")
    selection("ripgrep")
    check("nixith apply")
    selection(*pool)
    check('test "$(hello)" = "Hello, world!" && fd --version && tree --version')
    check("jq -n '6*7' >/tmp/sum && test \"$(cat /tmp/sum)\" = 42")
    check("nit verify")
    check("nixith rollback")
    selection("ripgrep")
    check("busybox cmp /tmp/initial.lock /profile/nit.lock && ! command -v hello && ! command -v jq")
    check("nixith plan demo")
    check("test ! -e /run/report.log && ! command -v jq")
    check("nixith apply demo")
    selection("jq", "ripgrep")
    check('test "$(cat /run/report.log)" = 42')
    check("nit verify")
    serial.wait_boot(timeout=90)


def boot(command, work, env, arch, tcg):
    native = arch == os.uname().machine
    key, emulator = (("QEMU_AARCH64", arm64_runtime.local_qemu(root)) if arch == "aarch64"
                     else ("QEMU", os.environ.get("QEMU", "qemu-system-x86_64")))
    binary = shutil.which(emulator)
    require(binary, f"set {key} to the local emulator")
    flags = [] if native else ["--system", arch + "-linux"]
    if tcg:
        flags.append("--tcg")
    proc = sp.Popen([*command, *flags], cwd=work, env={**env, key: str(Path(binary).absolute())},
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        log = serial.wait(b"nixith> ", timeout=240)
        require(b"NIXITH-TTY ninit " in log, log[-1000:])
        serial.wait_boot(timeout=90)
        args = Path(f"/proc/{proc.pid}/cmdline").read_bytes().split(b"\0")
        kvm = native and not tcg and os.access("/dev/kvm", os.R_OK | os.W_OK)
        require(args[args.index(b"-accel") + 1] == (b"kvm" if kvm else b"tcg"), args)
        require(args[args.index(b"-nic") + 1] == b"none" and b"-nodefaults" in args, args)
        require(not set(args).intersection({b"-netdev", b"-drive", b"-blockdev", b"-device",
                                            b"-hda", b"-cdrom", b"-fsdev", b"-virtfs"}), args)
        lab(serial, arch)
        require(not any(work.iterdir()), list(work.iterdir()))
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output
                and b"Kernel panic" not in serial.data + output, output[-1000:])
        require(not any(work.iterdir()), list(work.iterdir()))
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    print("PASS", "default" if native else "--system", arch + "-linux", "KVM" if kvm else "TCG",
          "Linux 7.4.0 ninit, discovery, four installs, rollback, report 42, offline shutdown", flush=True)


def exercise(bundle, folder, tcg):
    native = os.uname().machine
    require(native in consoles, f"unsupported host for the default-target test: {native}")
    work, tools = folder / "empty", folder / "bin"
    work.mkdir()
    env = {"HOME": str(work), "TMPDIR": str(work), "PATH": str(tools)}
    command = [sys.executable, "-I", bundle]
    before = bundle.stat()
    info = sp.run([*command, "--check"], cwd=work, env=env, stdin=sp.DEVNULL,
                  capture_output=True, timeout=120)
    require(info.returncode == 0 and all(token in info.stdout for token in
            (b"x86_64-linux", b"aarch64-linux", b"7.4.0")), (info.stdout, info.stderr))
    require(not any(work.iterdir()), list(work.iterdir()))
    # Keep only the utility required by the local ARM64 emulator wrapper.
    tools.mkdir()
    if dirname := shutil.which("dirname"):
        (tools / "dirname").symlink_to(Path(dirname).absolute())
    other, = consoles.keys() - {native}
    for arch in (native, other):
        boot(command, work, env, arch, tcg)
    after = bundle.stat()
    require(os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns, "lab archive changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--tcg", action="store_true", help="force CPU emulation for both platforms")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith lab ") as tmp:
        exercise(options.bundle.absolute(), Path(tmp).resolve(), options.tcg)
