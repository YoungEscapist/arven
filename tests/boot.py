#!/usr/bin/env python3
"""Drive a real serial console, with optional DHCP on an isolated QEMU NIC."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import subprocess as sp
import sys
import time


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def check(directory):
    meta = json.loads((directory / "generation.json").read_text())
    if meta["format"] != "nixith-generation-1" or not meta["kernel"].startswith("7.4."):
        raise ValueError("expected a Nixith generation for Linux 7.4")
    for path, want in (("bzImage", meta["objects"]["kernel"]),
                       ("initrd", meta["initrd"]), ("nit.lock", meta["lock"])):
        if digest(directory / path) != want:
            raise ValueError(f"{path} changed after assembly")
    return meta


def machine(directory, network):
    accel = "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
    cmd = [os.environ.get("QEMU", "qemu-system-x86_64"), "-accel", accel, "-m", "640",
           # The local DWR Rattle binary uses AVX in its copy routine.
           "-cpu", "host" if accel == "kvm" else "max",
           "-smp", "2", "-nodefaults", "-no-user-config", "-no-reboot", "-display", "none",
           "-serial", "stdio", "-kernel", directory / "bzImage", "-initrd", directory / "initrd",
           "-append", "console=ttyS0 quiet panic=1 rdinit=/init nixith.test=1"]
    if network:
        # QEMU's restricted user network can answer DHCP locally.
        cmd += ["-netdev", "user,id=private,restrict=on", "-device", "virtio-net-pci,netdev=private"]
    else:
        cmd += ["-nic", "none"]
    return cmd


class Serial:
    def __init__(self, process):
        self.p = process
        self.data = b""
        self.offset = 0

    def wait(self, needle, timeout=30):
        until = time.monotonic() + timeout
        while needle not in self.data[self.offset:]:
            left = until - time.monotonic()
            if left <= 0 or not select.select([self.p.stdout], [], [], max(0, left))[0]:
                raise TimeoutError(needle)
            chunk = os.read(self.p.stdout.fileno(), 16384)
            if not chunk:
                raise RuntimeError(f"VM shutdown before {needle!r}")
            self.data += chunk
            if len(self.data) > 1024 * 1024:
                raise RuntimeError("excessive console output")
        end = self.data.index(needle, self.offset) + len(needle)
        response = self.data[self.offset:end]
        self.offset = end
        return response.replace(b"\r", b"")

    def send(self, line):
        self.p.stdin.write(line.encode() + b"\n")
        self.p.stdin.flush()

    def command(self, line, timeout=20):
        self.send(line + '; echo __RESULT_$?')
        data = self.wait(b"nixith> ", timeout)
        if b"\n__RESULT_0\n" not in data:
            raise RuntimeError(f"failed VM command {line!r}: {data!r}")
        return data


def memory(serial):
    mem = serial.command("busybox grep -E '^Mem(Total|Available):' /proc/meminfo")
    kb = {k.decode(): int(v) for k, v in re.findall(rb"Mem(Total|Available):\s+(\d+)", mem)}
    return kb["Total"] - kb["Available"]


def desktop_session(serial, profile):
    """Require two distinct unprivileged sessions, each with a client frame."""
    prefix = {"iwc": "iwc", "dwr-rattle": "dwr"}[profile]
    control = f"/run/session/{prefix}-wayland-0.sock"
    serial.command("test ! -e /run/session && test ! -e /run/frame.log")
    results = {}
    seen = set()
    for iteration in (1, 2):
        try:
            serial.command("svc start frame")
        except RuntimeError:
            serial.command("cat /run/desktop.log /run/frame.log || :")
            raise
        if b"State: started" not in serial.command("svc status desktop"):
            raise RuntimeError("compositor has already exited")
        serial.command(f"test -S /run/session/wayland-0 && test -S {control}")
        serial.command('test "$(busybox stat -c %u:%a /run/session)" = 1000:700')
        status = serial.command('cat /proc/$(busybox pidof compositor)/status')
        pid = re.search(rb"\nPid:\s+([0-9]+)\n", status)
        if not pid or pid[1] in seen or not re.search(rb"\nUid:\s+1000\s+1000\s+1000\s+1000\n", status):
            raise RuntimeError(f"unexpected compositor identity: {status!r}")
        seen.add(pid[1])
        log = serial.command("cat /run/frame.log")
        frames = re.findall(rb"^NIXITH-FRAME uid=1000 outputs=1 frames=1 boot=(\d+\.\d+)$", log, re.M)
        if len(frames) != iteration:
            raise RuntimeError(f"missing frame callback: {log!r}")
        if iteration == 1:
            results.update(frame_guest_s=round(float(frames[0]), 5),
                           used_at_desktop_kib=memory(serial))
        serial.command("svc stop frame")
        serial.command("svc stop desktop")
        serial.command(f"test ! -e /run/session/wayland-0 && test ! -e {control}")
        serial.command("! busybox pidof compositor")
    return results


def boot(directory, network=True, verbose=False):
    meta = check(directory)
    manager = meta["system"]["init"]
    start = time.monotonic()
    p = sp.Popen(machine(directory, network), stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(p)
    try:
        bootlog = serial.wait(b"nixith> ", 40)
        tty = time.monotonic() - start
        marker = re.search(rb"NIXITH-TTY (\w+) ([0-9.]+)", bootlog)
        if not marker or marker.group(1).decode() != manager:
            raise RuntimeError("wrong PID 1")
        used = memory(serial)
        profile = meta["system"]["desktop"]
        metrics = {}
        if profile != "console":
            metrics = desktop_session(serial, profile)
        serial.command('test ! -e /run/lease && test ! -e /sys/class/net/eth0')
        net = None
        if network:
            serial.command("svc start network")
            net = time.monotonic() - start
            serial.command('test "$(cat /run/lease)" = "10.0.2.15"')
            serial.command('ip -4 addr show eth0 | busybox grep -q "10.0.2.15/24"')
            ready = serial.command("cat /run/network-ready")
            metrics["network_guest_s"] = float(re.search(rb"\n([0-9]+\.[0-9]+)\n", ready)[1])
        serial.command('test "$(tty)" = /dev/ttyS0')
        serial.command('test -f /sys/fs/cgroup/cgroup.controllers && test -d /dev/shm')
        serial.command(f'test "$(uname -r)" = "{meta["kernel"]}"')
        serial.command(f'test "$(hostname)" = "{meta["system"]["hostname"]}"')
        serial.command('! command -v nix && ! command -v nix-daemon && ! command -v nix-store')
        serial.command('rg --no-config -q "^ID=nixith$" /etc/os-release')
        if "hello\t" in (directory / "nit.lock").read_text():
            serial.command('test "$(hello)" = "Hello, world!"')
        else:
            serial.command('! command -v hello')
        status = serial.command("svc status boot")
        if not re.search(rb"State: started", status, re.I):
            raise RuntimeError("boot target is down")
        serial.send("off")
        try:
            output, _ = p.communicate(timeout=18)
        except sp.TimeoutExpired as e:
            serial.data += e.output or b""
            raise
        serial.data += output
        if p.returncode or b"Kernel panic" in serial.data:
            raise RuntimeError("unclean VM shutdown")
        if b"NIXITH-SHUTDOWN" not in serial.data:
            raise RuntimeError("missing finalizer")
        for bad in (b"console failed", b"exceeded allowed stop", b"No such file or directory", b"[FAILED]"):
            if bad in serial.data:
                raise RuntimeError(f"boot or shutdown error: {bad!r}")
        report = {"init": manager, "release": meta["kernel"], "tty_guest_s": float(marker.group(2)),
                  "tty_host_s": round(tty, 4), "used_at_console_kib": used,
                  "desktop": profile, **metrics,
                  "network_host_s": round(net, 4) if net is not None else None}
        print(json.dumps(report, sort_keys=True))
        return report
    except BaseException:
        verbose = True
        raise
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(timeout=10)
        if verbose:
            print(serial.data.decode(errors="replace"), file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    boot(args.directory, not args.offline, args.verbose)
