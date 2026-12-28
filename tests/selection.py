#!/usr/bin/env python3
"""Check an explicitly selected package set and its source inside a Linux 7.4 VM."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys

import boot


def require(result, why):
    if not result:
        raise RuntimeError(why)


def exercise(directory):
    expected = boot.check(directory)
    require(expected["system"]["init"] == "ninit" and expected["kernel"] == "7.4.0",
            "expected the tools profile on Linux 7.4.0")
    process = sp.Popen(boot.machine(directory, False), stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = boot.Serial(process)
    try:
        serial.wait(b"nixith> ")
        serial.command('test "$(hostname)" = nixith-tools && test "$(uname -r)" = "7.4.0"')
        serial.command('test "$(cat /proc/1/comm)" = ninit && test "$(ls /sys/class/net)" = lo')
        serial.command("! command -v nix && ! command -v nix-daemon")
        require(b"Installed  fd hello jq rg tree\n" in serial.command("commands"), "wrong command list")
        serial.command("cd /etc/nixith/source && busybox cmp nit.lock /profile/nit.lock")
        serial.command("nit list > /tmp/installed")
        serial.command("cut -f1,2 /profile/nit.lock | tail -n +2 >/tmp/expected")
        serial.command("busybox cmp /tmp/installed /tmp/expected")
        serial.command('test "$(cut -f1 /tmp/installed | busybox xargs busybox echo)" = "fd hello jq ripgrep tree"')
        serial.command("nit list --lock catalog.lock | grep -q '^busybox'")
        for app in ("fd", "hello", "jq", "rg", "tree"):
            serial.command(f'test "$(command -v {app})" = /profile/bin/{app}')
        serial.command('test "$(hello)" = "Hello, world!"')
        serial.command("fd --type f '^system[.]nith$' . | rg -q 'system[.]nith$'")
        serial.command('test "$(echo 21 | jq -e \'. * 2\')" = 42')
        serial.command("tree -i . | rg -q '^services[.]nith$'")
        serial.command("echo hello | rg -q '^hello$'")
        serial.command("cp -r /etc/nixith/source /tmp/selected && cd /tmp/selected")
        serial.command("sed -i 's/ripgrep, hello, fd, jq, tree/hello, ripgrep/' system.nith")
        serial.command("nith system system.nith /tmp/two")
        serial.command("nit list --lock /tmp/two/nit.lock >/tmp/pair")
        serial.command('test "$(cut -f1 /tmp/pair | busybox xargs busybox echo)" = "hello ripgrep"')
        serial.command("nith plan --socket /run/ninitctl system.nith > /tmp/plan")
        serial.command('test "$(wc -l < /tmp/plan)" = 1 && grep -q "^revision .* system$" /tmp/plan')
        serial.command("sed -i 's/hello, ripgrep/hello/' system.nith")
        serial.command("! nith check system.nith >/tmp/error 2>&1")
        serial.command("rg -q 'ripgrep.*absent from lock' /tmp/error")
        serial.command('nit list > /tmp/after && busybox cmp /tmp/installed /tmp/after')
        serial.send("off")
        output, _ = process.communicate(timeout=20)
        serial.data += output
        require(not process.returncode and b"Kernel panic" not in serial.data
                and b"NIXITH-SHUTDOWN" in serial.data, "guest did not shut down cleanly")
        print("PASS offline fd, hello, jq, rg and tree; exported 2 of 6 pins; rejected missing service package")
    except BaseException:
        print(serial.data[-2600:].decode(errors="replace"), file=sys.stderr)
        raise
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    args = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    exercise(args.profiles / "tools")
