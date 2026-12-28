#!/usr/bin/env python3
"""Save one applied ARM64 project and boot it again with no host transfer device."""
import argparse
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import signal
import stat
import subprocess as sp
import sys
import tempfile

from boot import Serial


root = Path(__file__).resolve().parents[1]
reference = root / "configs/arm64"
inputs = ("system.nith", "catalog.lock", "etc/os-release", "etc/passwd", "etc/group", "etc/motd", "etc/hosts")


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checked_project(folder, expected):
    require({p.relative_to(folder).as_posix() for p in folder.rglob("*")} == {*inputs, "etc"},
            "expected seven project files and their etc directory")
    for path in (folder, folder / "etc"):
        require(path.lstat().st_mode == stat.S_IFDIR | 0o700, path)
    for name in inputs:
        path = folder / name
        require(path.lstat().st_mode == stat.S_IFREG | 0o600 and digest(path) == expected[name], path)


def check_machine(process, exporting, tcg):
    # The temporary preview stays alive to clean up its generation after QEMU exits.
    children = Path(f"/proc/{process.pid}/task/{process.pid}/children").read_text().split()
    require(len(children) == 1, children)
    args = Path(f"/proc/{children[0]}/cmdline").read_bytes().split(b"\0")
    kvm = not tcg and os.uname().machine == "aarch64" and os.access("/dev/kvm", os.R_OK | os.W_OK)
    for flag, value in ((b"-machine", b"virt,gic-version=3"), (b"-accel", b"kvm" if kvm else b"tcg"),
                        (b"-nic", b"none")):
        require(args.count(flag) == 1 and args[args.index(flag) + 1] == value, args)
    require(b"-nodefaults" in args and b"-no-user-config" in args, args)
    require(not set(args).intersection({b"-netdev", b"-drive", b"-blockdev", b"-fsdev",
                                        b"-virtfs", b"-hda", b"-cdrom"}), args)
    devices = [args[i + 1] for i, flag in enumerate(args) if flag == b"-device"]
    channels = [args[i + 1] for i, flag in enumerate(args) if flag == b"-chardev"]
    require(b"stdio,id=tty,signal=off" in channels, channels)
    if exporting:
        require(len(devices) == 2 and b"virtio-serial-device,id=transfer" in devices
                and any(d.startswith(b"virtserialport,") and b"name=org.nixith.export" in d
                        for d in devices), devices)
        require(len(channels) == 2 and any(re.fullmatch(rb"socket,id=project,fd=\d+", item)
                                           for item in channels), channels)
    else:
        require(not devices and len(channels) == 1, args)


def exercise(work, tcg):
    env = dict(os.environ, HOME=str(work), TMPDIR=str(work), NIXITH_CATALOGS=str(work / "no-extra-index"))
    for name in ("NIXITH_ARM_TOOLS", "NIXITH_ARM_PROGRAMS", "NITH", "NIT", "ARCHIVES", "METADATA",
                 "NIT_TREE", "NINIT_TREE", "NIT_METADATA_CACHE"):
        if name in env:
            env[name] = str(Path(env[name]).absolute())
    if "/" in env.get("QEMU_AARCH64", ""):
        env["QEMU_AARCH64"] = str(Path(env["QEMU_AARCH64"]).absolute())

    @contextmanager
    def guest(*, config=None, export=None):
        cmd = [root / "preview", "arm64"]
        if tcg:
            cmd.append("--tcg")
        if config:
            cmd += ["--config", config.relative_to(work)]
        if export:
            cmd += ["--export", export.relative_to(work)]
        proc = sp.Popen(cmd, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT,
                        start_new_session=True)
        serial = Serial(proc)

        def check(line, *needles):
            reply = serial.command(line, timeout=120)
            for needle in needles:
                require(needle.encode() in reply, (needle, reply[-600:]))
            return reply

        try:
            log = serial.wait(b"nixith> ", 180)
            require(b"NIXITH-TTY ninit " in log and b"Nith system in RAM" in log, log[-1000:])
            serial.wait_boot(timeout=90)
            check_machine(proc, export is not None, tcg)
            check('test "$(uname -mr)" = "7.4.0 aarch64" && test "$(tty)" = /dev/ttyAMA0')
            check('test "$(ls /sys/class/net)" = lo && test -z "$(ls /sys/block)"')
            check('test "$(cat /proc/1/comm)" = ninit && ! command -v nix && ! command -v qemu-aarch64')
            check('cd /etc/nixith/source && test "$(nixith source)" = "$PWD/system.nith"')
            check('test "$(head -n1 nit.lock | cut -f4)" = aarch64-linux')
            if export:
                require(not os.path.lexists(export), "export created during boot")
                check('test -c /dev/vport0p1 && test "$(cat /sys/class/virtio-ports/vport0p1/name)" = org.nixith.export')
                check("commands", "nixith export")
            else:
                check("test ! -e /dev/vport0p1 && test ! -f /lib/nixith/export-drivers")
                check("! commands | grep -q 'nixith export'")
                check("! nixith help | grep -q export")
                check("! nixith export")
            yield check
            if export:
                require(not os.path.lexists(export), "project was published before off")
            serial.send("off")
            output, _ = proc.communicate(timeout=90)
            serial.data += output
            require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output
                    and b"Kernel panic" not in serial.data and b"Traceback" not in serial.data, output[-1000:])
        except BaseException:
            sys.stderr.buffer.write(serial.data[-2600:])
            raise
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=10)

    expected = {name: digest(reference / name) for name in inputs}
    expected["system.nith"] = digest(reference / "report.nith")
    result = work / "сохранённый проект ARM64"
    saved = result / "system.nith"
    with guest(export=result) as check:
        check("! nixith export demo", "apply demo first")
        check("! command -v hello && test ! -e /run/report.log")
        check("nixith apply demo", "Package generation 2  Service generation 2")
        check("hello", "\nHello, world!\n")
        check("cat /run/report.log", "\nHello, world!\n")
        check("nit verify", "generation 2 verified, 9 store paths")
        check("busybox sha256sum report.nith", expected["system.nith"])
        check("nixith export demo", "Export queued")
        check("! nixith export demo", "already exported")
        require(not os.path.lexists(result), "export command published the project immediately")
    checked_project(result, expected)
    print("PASS applied ARM64 demo, single transfer, seven exact private files after off", flush=True)

    with guest(config=saved) as check:
        check("test ! -e report.nith && ! commands | grep -q 'apply demo'")
        check("busybox sha256sum " + " ".join(inputs), *(f"{v}  {k}" for k, v in expected.items()))
        check("svc status report", "State: started")
        check("hello", "\nHello, world!\n")
        check("cat /run/report.log", "\nHello, world!\n")
        check("nit verify", "generation 1 verified, 9 store paths")
        check("busybox cmp /profile/nit.lock catalog.lock")
        check("nith system system.nith /tmp/check && busybox diff -r /tmp/check/services /etc/nixith/services")
    checked_project(result, expected)
    print("PASS saved ARM64 project booted without a port, network or disk", flush=True)

    # Reuse the personal project in this private test directory, with no user files as inputs.
    skipped = work / "без отправки"
    with guest(config=saved, export=skipped) as check:
        check("test ! -e report.nith && ! commands | grep -q 'export demo'")
        check("cat /run/report.log", "\nHello, world!\n")
        check("echo '# RAM only' >>system.nith")
    require(not os.path.lexists(skipped), "a guest that sent nothing created a project")
    checked_project(result, expected)
    require(set(work.iterdir()) == {result}, list(work.iterdir()))
    print("PASS --config with --export and no send, original project unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tcg", action="store_true", help="force ARM64 CPU emulation")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith arm64 export ") as tmp:
        exercise(Path(tmp).resolve(), options.tcg)
