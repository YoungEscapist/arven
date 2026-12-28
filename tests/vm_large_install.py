#!/usr/bin/env python3
"""Exercise an optional 125 MiB NAR and an added service under a low process limit."""
import argparse
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import tempfile

from boot import Serial, limit_clients


root = Path(__file__).resolve().parents[1]
vm = root / "nixith-vm"


def exercise(work, entry):
    env = dict(os.environ, TMPDIR=str(work))
    if entry is None:
        project = work / "personal"
        sp.run([vm, "init", project, "--no-nix", "--packages", "file", "--optional", "which", "qemu-user"],
               env=env, check=True, timeout=30)
        entry = project / "system.nith"
    before = entry.read_bytes()
    source = b"[ripgrep, file] optional [qemu-user, which]"
    if before.count(source) != 1:
        raise ValueError(f"expected a personal project with {source.decode()}")
    proc = sp.Popen([root / "preview", "system", "--config", entry], env=env, cwd=work,
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)

    def check(cmd, *needles):
        result = serial.command(cmd, timeout=90)
        if any(s.encode() not in result for s in needles):
            raise AssertionError((cmd, result))
        return result

    def space():
        result = check("busybox stat -f -c '%T %S %b %a' /var/lib/nit")
        match = re.search(rb"^tmpfs (\d+) (\d+) (\d+)$", result, re.M)
        if not match:
            raise AssertionError(result)
        block, total, free = map(int, match.groups())
        return (total * block) // 1024, (free * block) // 1024

    def quota(kib):
        # Only the private QEMU process created above receives serial commands.
        check(f"busybox mount -t tmpfs -o remount,size={kib}k tmpfs /")

    try:
        log = serial.wait(b"nixith> ", 90)
        if b"NIXITH-TTY ninit " not in log:
            raise AssertionError(log[-1000:])
        serial.wait_boot()
        check('test "$(uname -mr)" = "7.4.0 x86_64" && test "$(cat /proc/1/comm)" = ninit')
        check('test "$(ls /sys/class/net)" = lo && ! command -v nix')
        limit_clients(serial)
        check("cd /etc/nixith/source && cp system.nith /tmp/original")
        check("nit available", "which\tavailable", "qemu-user\tavailable")
        check("! command -v qemu-aarch64 && ! command -v which")
        check("nit verify", "generation 1 verified")
        check("sed -e 's/\\[ripgrep, file\\] optional \\[qemu-user, which\\]/[ripgrep, file, qemu-user, which]/' "
              "-e 's/requires = \\[console\\]/requires = [console, identify]/' /tmp/original >system.nith")
        check("echo 'service identify { type = oneshot exec = [\"pkg:file/file\", \"-Lb\", "
              "\"/profile/bin/qemu-aarch64\"] log = \"/run/identify.log\" }' >> system.nith")
        check("nixith plan", "+ qemu-user", "+ which", "start identify")
        check("test ! -e /run/identify.log && ! command -v qemu-aarch64")
        total, before_free = space()
        memory = check("busybox head -n1 /proc/meminfo")
        kb = int(re.search(rb"^MemTotal:\s+(\d+) kB", memory, re.M)[1])
        if total > kb * 65 // 100 + 4 or before_free < 125 * 1024:
            raise AssertionError((total, before_free, kb))
        # Deliberately fill only this guest filesystem. Neither an unverified
        # segment nor the candidate selection may survive the failure.
        quota(total - before_free + 32768)
        check("! nixith apply", "No space left on device", "restored previous selections")
        check("nit verify", "generation 1 verified")
        check("nixith status", "Package generation 1  Service generation 1")
        check('test ! -e /run/identify.log && test ! -e /run/nith/transaction && ! command -v qemu-aarch64')
        check('test -z "$(busybox find /var/lib/nit -name .nit-spool -o -name \'.nit-work-*\')"')
        quota(total)
        if space()[1] + 1024 < before_free:
            raise AssertionError("failed staging retained space")
        check("nixith apply", "Service generation 2")
        print(f"Guest tmpfs {total} KiB, free {before_free} → {space()[1]} KiB. ENOSPC recovery passed.")
        check("nit verify", "generation 2 verified")
        check('test "$(which qemu-aarch64)" = /profile/bin/qemu-aarch64')
        check("cat /run/identify.log", "ELF 64-bit", "x86-64")
        check('test -z "$(busybox find /var/lib/nit -name .nit-spool)"')
        check("nixith apply", "generation 2 unchanged")
        check('test "$(wc -l </run/identify.log)" = 1')
        check("nixith rollback", "Package generation 1  Service generation 1")
        check("nit verify", "generation 1 verified")
        check('! command -v qemu-aarch64 && ! command -v which && test -x /profile/bin/file')
        check("svc status boot", "State: started")
        serial.send("off")
        output, _ = proc.communicate(timeout=20)
        if proc.returncode or b"NIXITH-SHUTDOWN" not in output or entry.read_bytes() != before:
            raise AssertionError("unclean shutdown or changed host project")
        print("PASS Linux 7.4.0, optional qemu-user + which, ELF checked by a service, idempotence and rollback")
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="already prepared personal system.nith")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp), args.config.absolute() if args.config else None)
