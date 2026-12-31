#!/usr/bin/env python3
"""Exercise the actual interactive launcher and guest commands in three fresh VMs."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys

from boot import Serial

launcher = Path(__file__).resolve().parents[1] / "tools/console.py"


def expect(reply, *items):
    for item in items:
        if item.encode() not in reply:
            raise RuntimeError(f"console is missing {item!r}")


def developer_tools(serial, guide, manager, profile):
    """Test the actual binaries, copied project and catalogue on a clean boot."""
    expect(guide, "nit list", "nit search grep", "nith check /etc/nixith/source/system.nith",
           "nit systems", "nit show --system aarch64-linux hello")
    expect(serial.command("nit --help"), "nit list", "nit systems")
    active = serial.command("nit list")
    expect(active, "\nripgrep\t15.2.0\n")
    if (b"\nhello\t2.12.3\n" in active) != (profile == "apps"):
        raise RuntimeError("unexpected installed package selection")
    expect(serial.command("nit search grep"), "\nripgrep\t15.2.0\n")
    expect(serial.command("nit show hello"), "name: hello", "system: x86_64-linux", "path: /nix/store/")
    expect(serial.command("nit systems"), "\naarch64-linux\t6\nx86_64-linux\t6\n")
    expect(serial.command("nit search --system aarch64-linux grep"), "\nripgrep\t15.2.0\n")
    expect(serial.command("nit show --system aarch64-linux hello"), "system: aarch64-linux",
           "path: /nix/store/b318wvblm7d6g1w0srl85di4jx9w2an3-hello-2.12.3")
    if serial.command("nit list") != active:
        raise RuntimeError("foreign catalogue lookup changed the active profile")
    serial.command("cp -r /etc/nit /tmp/tampered")
    # Keep the TSV well formed. Alter an x86-only path before an ARM lookup.
    serial.command("sed -i '/^x86_64-linux/s/-busybox-1.37.0/-busybox-1.37.1/' /tmp/tampered/index.tsv")
    for action in ("list --config /tmp/tampered", "systems --config /tmp/tampered",
                   "show --config /tmp/tampered --system aarch64-linux hello"):
        serial.command(f"! nit {action} >/tmp/result && test ! -s /tmp/result")
    serial.command("cp /profile/nit.lock /tmp/wrong && echo changed >>/tmp/wrong")
    serial.command("! nit list --lock /tmp/wrong >/tmp/result && test ! -s /tmp/result")
    serial.command("cd /etc/nixith/source && busybox cmp nit.lock /profile/nit.lock")
    expect(serial.command("nith check system.nith"), "OK: 4 units")
    serial.command("nith system system.nith /tmp/export")
    serial.command("busybox cmp /tmp/export/nit.lock /profile/nit.lock")
    serial.command("busybox diff -r /tmp/export/services /etc/nixith/services")
    if manager == "ninit":
        serial.command("nith plan --socket /run/ninitctl system.nith > /tmp/plan")
        serial.command("grep -q '^revision .* system$' /tmp/plan && test $(wc -l < /tmp/plan) = 1")
        serial.command("cp -r /etc/nixith/source /tmp/alternative")
        serial.command("sed -i 's/requires = \\[console\\]/requires = [console, network]/' "
                       "/tmp/alternative/services.nith")
        plan = serial.command("nith plan --socket /run/ninitctl /tmp/alternative/system.nith")
        expect(plan, "start network")
        expect(serial.command("svc status network"), "State: stopped")
    serial.command("cd /root")


def exercise(directory, profile, network):
    manager = "dinit" if profile == "dinit" else "ninit"
    args = [sys.executable, launcher, directory / profile]
    if network:
        args.append("--network")
    process = sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(process)
    try:
        start = serial.wait(b"nixith> ", timeout=40)
        expect(start, "NixithOS Next", "isolated VM", '"commands"', '"off"', f"NIXITH-TTY {manager} ")
        serial.command('test "$(tty)" = /dev/ttyS0')
        serial.command(f'test "$(cat /proc/1/comm)" = {manager}')
        serial.command('uname -r | grep -q "^7[.]4[.]"')
        guide = serial.command("commands")
        expect(guide, "svc list", "svc --help", "busybox --list", "off", "changes in RAM",
               "cat /etc/nixith/source/services.nith", "Installed  " + ("hello rg" if profile == "apps" else "rg"))
        if any(s in guide for s in (b"live apply", b"nixith apply", b"nit install")):
            raise RuntimeError("guide advertised an unavailable editing mode")
        expect(serial.command("help"), "Built-in commands", "alias")
        expect(serial.command("svc list"), "verify-package", "console", "boot")
        expect(serial.command("svc status boot").lower(), "state: started")
        service_help = serial.command("svc --help")
        expect(service_help, f"Services ({manager})", "svc status boot", "svc start NAME")
        if manager == "ninit":
            expect(service_help, "svc snapshot")
            expect(serial.command("svc snapshot"), "ninit-snapshot-1", "verify-package")
        else:
            expect(service_help, "dinitctl --help")
            if b"svc snapshot" in service_help:
                raise RuntimeError("dinit help advertised an unsupported command")

        # Each line also checks that ash returns to the ordinary prompt.
        serial.command("mkdir /tmp/guide && echo ready > /tmp/guide/status")
        serial.command("cp /tmp/guide/status /tmp/guide/copy && grep -qx ready /tmp/guide/copy")
        serial.command("rm -r /tmp/guide && test ! -e /tmp/guide")
        serial.command("free >/dev/null && uptime >/dev/null")
        serial.command("rg -q '^ID=nixith$' /etc/os-release")
        if profile == "apps":
            expect(guide, "Example    hello")
            expect(serial.command("hello"), "Hello, world!")
        elif b"Example    hello" in guide:
            raise RuntimeError("guide advertised an unavailable package")

        developer_tools(serial, guide, manager, profile)
        serial.command("test ! -e /run/lease")
        if network:
            expect(guide, "svc start network", "restricted DHCP")
            serial.command("svc start network")
            serial.command('test "$(cat /run/lease)" = "10.0.2.15"')
            serial.command('ip -4 addr show eth0 | grep -q "10.0.2.15/24"')
            expect(serial.command("commands"), "DHCP address 10.0.2.15")
        else:
            expect(guide, "Offline", "--network")
            if b"svc start network" in guide:
                raise RuntimeError("guide advertised networking without a NIC")
            serial.command('test "$(ls /sys/class/net)" = lo')

        serial.send("off")
        output, _ = process.communicate(timeout=18)
        serial.data += output
        if process.returncode or b"Kernel panic" in serial.data:
            raise RuntimeError("unclean VM shutdown")
        expect(serial.data, "NIXITH-SHUTDOWN")
        print(f"PASS console {profile}, {manager}, {'DHCP' if network else 'offline'}", flush=True)
    except BaseException:
        print(serial.data[-4500:].decode(errors="replace"), file=sys.stderr)
        raise
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory with ninit, dinit and apps generations")
    args = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    for profile in ("ninit", "apps", "dinit"):
        exercise(args.directory, profile, network=profile != "apps")
