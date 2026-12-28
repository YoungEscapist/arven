#!/usr/bin/env python3
"""Exercise a private unprivileged Nith service graph in the diskless x86-64 VM."""
import argparse
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess as sp
import sys
import tempfile

from boot import Serial


root = Path(__file__).resolve().parents[1]


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def machine(pid, tcg):
    proc = Path("/proc") / str(pid)
    args = (proc / "cmdline").read_bytes().split(b"\0")
    if b"-accel" not in args:
        children = (proc / "task" / str(pid) / "children").read_text().split()
        require(len(children) == 1, children)
        args = (Path("/proc") / children[0] / "cmdline").read_bytes().split(b"\0")
    kvm = not tcg and os.uname().machine == "x86_64" and os.access("/dev/kvm", os.R_OK | os.W_OK)
    require(args[args.index(b"-accel") + 1] == (b"kvm" if kvm else b"tcg"), args)
    require(args.count(b"-nic") == 1 and args[args.index(b"-nic") + 1] == b"none", args)
    require(b"-nodefaults" in args and b"-no-user-config" in args and not set(args).intersection({
        b"-netdev", b"-net", b"-drive", b"-blockdev", b"-device", b"-hda", b"-hdb", b"-cdrom",
        b"-fsdev", b"-virtfs", b"-virtfs_synth", b"-usbdevice"}), args)
    return "KVM" if kvm else "TCG"


def unprivileged(output):
    fields = {key: value.split() for key, value in re.findall(rb"^(\w+):([^\n]*)$", output, re.M)}
    require(fields[b"Uid"] == fields[b"Gid"] == [b"1000"] * 4, fields)
    require(set(fields[b"Groups"]) <= {b"1000"} and fields[b"NoNewPrivs"] == [b"1"], fields)
    for cap in (b"CapInh", b"CapPrm", b"CapEff", b"CapAmb"):
        require(int(fields[cap][0], 16) == 0, (cap, fields[cap]))


def session(serial):
    def check(cmd, *needles):
        reply = serial.command(cmd, timeout=90)
        for word in needles:
            require(word in reply, (word, reply))
        return reply

    def snapshot(*extra):
        reply = check("svc snapshot")
        header = re.search(rb"^ninit-snapshot-1\t([0-9a-f-]+)\t(user@demo:[0-9a-f]+\.[0-9a-f]+)\t(\d+)$",
                           reply, re.M)
        require(header, reply)
        count = int(header[3])
        rows = [row.split(b"\t") for row in reply[header.end() + 1:].splitlines()[:count]]
        require(len(rows) == count and all(len(row) == 9 and row[1] == b"up" for row in rows), reply)
        jobs = {row[0]: int(row[2]) for row in rows}
        require(set(jobs) == {b"boot", b"worker", *extra} and len(jobs) == count, reply)
        require(jobs[b"worker"] > 1, reply)
        return header[1], header[2], jobs

    serial.wait_boot(timeout=90)
    check('test "$(uname -mr)" = "7.4.0 x86_64" && test "$(cat /proc/1/comm)" = ninit')
    check('test "$(ls /sys/class/net)" = lo && test ! -e /dev/vport0p1')
    check('test "$(id -un)" = demo && test "$HOME" = /home/demo && test "$XDG_RUNTIME_DIR" = /run/user/1000')
    check('test "$(busybox stat -c %u:%a "$XDG_RUNTIME_DIR")" = 1000:700')
    unprivileged(check("cat /proc/$$/status"))
    check('test ! -w /etc && test ! -w /etc/passwd && test ! -x /root')
    check("! busybox touch /etc/denied")
    check("! ls /root")
    check("test -S /run/ninitctl && test ! -w /run/ninitctl")
    check("! /bin/ninitctl -p /run/ninitctl list", b"Permission denied")
    check("commands", b"svc", b"off")
    check("rg -q '^ID=nixith$' /etc/os-release && test \"$(hello)\" = 'Hello, world!'")
    check("nit list", b"hello\t", b"ripgrep\t")
    check('test "$(svc source)" = /home/demo/services.nith && cd "$HOME" && test -w services.nith')
    initial = snapshot()
    _, scope, jobs = initial
    worker = jobs[b"worker"]
    unprivileged(check(f"cat /proc/{worker}/status"))

    def stable(*extra):
        current = snapshot(*extra)
        require(current[1] == scope and current[2][b"worker"] == worker, current)
        return current

    check("svc plan demo", b"start greeting")
    check("test ! -e greeting.log")
    require(stable() == initial, "plan changed the service graph")
    check("svc apply demo")
    check('test "$(cat /home/demo/greeting.log)" = "Hello, world!"')
    check('test "$(busybox stat -c %u greeting.log)" = 1000')
    stable(b"greeting")
    check("svc rollback")
    stable()

    # Change the user's own Nith file. An invalid edit must preserve both PIDs.
    check("busybox sed -i 's/requires = \\[worker\\]/requires = [worker, timer]/' services.nith")
    check("echo 'service timer { exec = [\"/bin/busybox\", \"sleep\", \"3600\"] }' >>services.nith")
    check("svc plan", b"start timer")
    stable()
    check("svc apply")
    active = stable(b"timer")
    timer = active[2][b"timer"]
    require(timer > 1 and timer != worker, active)
    unprivileged(check(f"cat /proc/{timer}/status"))
    check("echo 'service broken {' >>services.nith")
    check("! svc plan")
    check("! svc apply")
    require(stable(b"timer") == active, "failed edit disturbed running user services")
    check("svc rollback")
    stable()
    check("test \"$(cat /proc/1/comm)\" = ninit && test ! -w /run/ninitctl")


def exercise(directory, work, tcg):
    binary = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, "set QEMU to a local qemu-system-x86_64 executable")
    env = dict(HOME=str(work), TMPDIR=str(work), PATH=str(work / "absent"),
               PYTHONDONTWRITEBYTECODE="1", NIXITH_USER=str(directory), QEMU=str(Path(binary).absolute()))
    command = [sys.executable, root / "preview", "user"]
    if tcg:
        command.append("--tcg")
    proc = sp.Popen(command, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        log = serial.wait(b"nixith> ", timeout=240)
        require(b"NIXITH-INIT ninit " in log, log[-1200:])
        accel = machine(proc.pid, tcg)
        session(serial)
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
    print("PASS", accel, "Linux 7.4.0 ninit, isolated UID 1000 shell and workers, denied system control,"
          " user plan, greeting, PID retention, failed edit, rollback and clean shutdown")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tcg", action="store_true", help="force CPU emulation")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith user ") as tmp:
        exercise(options.directory.absolute(), Path(tmp).resolve(), options.tcg)
