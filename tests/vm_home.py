#!/usr/bin/env python3
"""Carry demo's draft and files between two diskless VMs, with explicit save and clean exit."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess as sp
import sys
import tempfile

from boot import Serial
import arm64_runtime as arm


root = Path(__file__).resolve().parents[1]


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def snapshot(directory):
    require(directory.lstat().st_mode == stat.S_IFDIR | 0o700, directory)
    result = {}
    for item in directory.rglob("*"):
        mode = item.lstat().st_mode
        if stat.S_ISDIR(mode):
            result[item.relative_to(directory)] = None
        else:
            require(mode == stat.S_IFREG | 0o600, item)
            with item.open("rb") as stream:
                result[item.relative_to(directory)] = hashlib.file_digest(stream, "sha256").digest()
    require(result, "empty home store")
    return result


def machine(proc, arch, store, tcg=False, config=None):
    children = Path(f"/proc/{proc.pid}/task/{proc.pid}/children").read_text().split()
    require(len(children) == 1, children)
    pid = int(children[0])
    args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    require(not any(os.fsencode(store) in arg for arg in args), "host store path given to QEMU")
    if config is not None:
        require(not any(os.fsencode(config) in arg for arg in args), "host draft path given to QEMU")
    kvm = not tcg and os.uname().machine == arch and os.access("/dev/kvm", os.R_OK | os.W_OK)
    for option, value in ((b"-nic", b"none"), (b"-accel", b"kvm" if kvm else b"tcg")):
        require(args.count(option) == 1 and args[args.index(option) + 1] == value, args)
    require(b"-nodefaults" in args and b"-no-user-config" in args and not set(args).intersection({
        b"-netdev", b"-net", b"-drive", b"-blockdev", b"-hda", b"-hdb", b"-cdrom", b"-fsdev",
        b"-virtfs", b"-virtfs_synth", b"-usbdevice"}), args)
    devices = [args[i + 1].split(b",")[0] for i, flag in enumerate(args) if flag == b"-device"]
    bus = b"virtio-serial-device" if arch == "aarch64" else b"virtio-serial-pci"
    require(sorted(devices) == sorted([bus, b"virtserialport"]), devices)
    return pid


@contextmanager
def guest(store, arch="x86_64", *, restore=None, interrupt=False, archive=None, tcg=False,
          packages=False, config=None, expect_hint=None, hosted=None, discovery=False):
    target = arch + "-linux"
    env = dict(os.environ, HOME=str(store.parent), TMPDIR=str(store.parent), PYTHONDONTWRITEBYTECODE="1")
    path = shutil.which(arm.local_qemu(root) if arch == "aarch64" else env.get("QEMU", "qemu-system-x86_64"))
    require(path, f"set QEMU for {target}")
    if archive is None:
        cwd = root
        command = [sys.executable, root / "preview", "user"]
        if discovery:
            require(hosted is not None, "provide the discovery archive")
            command.append("--nixpkgs")
            env["NIXITH_DISCOVERY"] = str(hosted)
        elif hosted is not None:
            command += ["--archive", hosted]
    else:
        require(hosted is None and not discovery, "choose one archive mode")
        cwd = store.parent / "empty"
        require(not any(cwd.iterdir()), "standalone test requires an empty directory")
        env = dict(HOME=str(cwd), TMPDIR=str(cwd), PATH=str(store.parent / "tools"))
        command = [sys.executable, "-I", archive]
    env["QEMU_AARCH64" if arch == "aarch64" else "QEMU"] = str(Path(path).absolute())
    command += ["--home", store, "--system", target]
    if packages and archive is None:
        command.append("--packages")
    if config is not None:
        command += ["--config", config]
    if tcg:
        command.append("--tcg")
    if restore is not None:
        command += ["--restore", str(restore)]
    proc = sp.Popen(command, cwd=cwd, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        log = serial.wait(b"nixith> ", timeout=240)
        require(b"NIXITH-INIT ninit " in log, log[-1000:])
        if expect_hint is not None:
            require(expect_hint in log, log[-1000:])
        pid = machine(proc, arch, store, tcg, config)
        if hosted is not None:
            args = Path(f"/proc/{pid}/cmdline").read_bytes()
            require(os.fsencode(hosted) not in args, "archive path given to QEMU")
        serial.wait_boot(timeout=90)
        check = serial.command
        check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(id -u)" = 1000 && cd /home/demo')
        check('test "$(ls /sys/class/net)" = lo && test -c /dev/vport0p1 && test ! -w /dev/vport0p1')
        check('test "$(cat /sys/class/virtio-ports/vport0p1/name)" = org.nixith.home')
        check("home status")
        check("! home _send")
        yield check
        if interrupt:
            # Kill only this launcher's verified QEMU child. Its parent must
            # detect the abnormal exit and refuse the queued snapshot.
            fd = os.pidfd_open(pid)
            try:
                require(proc.poll() is None and machine(proc, arch, store, tcg, config) == pid, "QEMU child changed")
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            finally:
                os.close(fd)
        else:
            serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(b"Kernel panic" not in serial.data + output and b"Traceback" not in output, output[-1500:])
        if interrupt:
            require(proc.returncode != 0, output[-1500:])
        else:
            require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output, output[-1500:])
        if archive is not None:
            require(not any(cwd.iterdir()), "standalone console left unexpected files")
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2200:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)


def exercise(store):
    with guest(store) as check:
        for command in ("ln -s /etc/passwd refused", "mkfifo refused"):
            check(f"busybox {command}")
            check("! home save", timeout=10)
            check("busybox rm refused")
        check("busybox mkdir -p 'notes/my files' notes/empty && busybox touch notes/.empty")
        check("echo first >'notes/my files/version' && echo run >tool && busybox chmod 755 tool")
        check("busybox dd if=/dev/zero of=data bs=4096 count=257 && printf '\\000\\377\\012' >>data")
        check("busybox sed -i 's/requires = \\[worker\\]/requires = [worker, timer]/' services.nith")
        check("echo 'service timer { exec = [\"/bin/busybox\", \"sleep\", \"3600\"] }' >>services.nith")
        check("home save", timeout=60)
        check("home status")
        check("echo late >late && echo changed >'notes/my files/version'")
        check("! home save")
        require(not os.path.lexists(store), "published before shutdown")
    first = snapshot(store)

    with guest(store, "aarch64") as check:
        check("test \"$(cat 'notes/my files/version')\" = first && test ! -e late")
        check("test -d notes/empty && test -f notes/.empty && test ! -s notes/.empty")
        expected = hashlib.sha256(bytes(4096 * 257) + b"\x00\xff\n").hexdigest()
        require(f"{expected}  data".encode() in check("busybox sha256sum data"), "binary content changed")
        for path, mode in (("data", 600), ("tool", 700), ("notes", 700), ("services.nith", 600)):
            check(f'test "$(busybox stat -c %u:%g:%a {path})" = 1000:1000:{mode}')
        require(b"\ntimer\t" not in check("svc snapshot"), "restored draft ran at boot")
        require(b"start timer" in check("svc plan"), "timer missing from restored draft")
        check("svc apply", timeout=90)
        require(b"State: started" in check("svc status timer"), "timer failed")
        check("svc rollback", timeout=90)
        require(b"\ntimer\t" not in check("svc snapshot"), "timer survived rollback")
        check("echo second >'notes/my files/version'")
        check("home save", timeout=60)
    second = snapshot(store)
    require(first.items() < second.items(), "save must append a new immutable generation")

    with guest(store, restore=1) as check:
        check("test \"$(cat 'notes/my files/version')\" = first && echo cancelled >message")
        check("home save", timeout=60)
        check("home cancel")
        check("home status")
    require(snapshot(store) == second, "cancel changed the home store")
    with guest(store, interrupt=True) as check:
        check("test \"$(cat 'notes/my files/version')\" = second && test ! -e message")
        check("echo interrupted >message")
        check("home save", timeout=60)
    require(snapshot(store) == second, "abnormal exit changed the home store")
    print("PASS diskless user home x86-64 to ARM64, explicit Nith activation, restore, cancel and QEMU interruption")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith home ") as tmp:
        exercise(Path(tmp).resolve() / "private home")
