#!/usr/bin/env python3
"""Exercise the ordinary system client and the documented editor in a disposable VM."""
import argparse
import os
from pathlib import Path
import signal
import subprocess as sp
import tempfile

from boot import Serial


root = Path(__file__).resolve().parents[1]


def require(ok, reason):
    if not ok:
        raise AssertionError(reason)


def exercise(work, fish):
    cmd = [root / "preview", "system"]
    env = {**os.environ, "TMPDIR": str(work), "NIXITH_CLIENT": str(root / "build/nixith-system")}
    if fish:
        cmd = ["fish", "-N", "-c", "exec $argv", *cmd]
        env = {key: env[key] for key in ("HOME", "PATH", "TMPDIR")}
    entry = root / "configs/console/system.nith"
    before = entry.read_bytes()
    lines = before.decode().splitlines()
    packages = next(i for i, line in enumerate(lines, 1)
                    if line.startswith("packages ") and line.endswith("[ripgrep]"))
    child = sp.Popen(cmd, cwd=work, env=env, start_new_session=True,
                     stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(child)

    def check(line, *parts):
        reply = serial.command(line)
        for part in parts:
            require(part.encode() in reply, (part, reply))

    try:
        log = serial.wait(b"nixith> ", 60)
        require(b"Nith system in RAM" in log and b"NIXITH-TTY ninit " in log, log[-1000:])
        check('test "$(uname -r)" = 7.4.0 && test "$(ls /sys/class/net)" = lo')
        check('console=$$; test "$(cat /proc/1/comm)" = ninit')
        check("nixith source", "\n/etc/nixith/source/system.nith\n")
        check("nixith status", "Package generation 1  Service generation 1")
        check("nixith ps", "SERVICE\tSTATE\tPID\tTYPE", "verify-package\tup\t-\tscripted", "console\tup\t")
        check('test "$(nixith ps console | busybox awk \'NR==2 {print $3}\')" = "$console"')
        check("! nixith ps unknown", "unknown unit")
        check('src=$(nixith source) && busybox cp "$src" /tmp/original')
        check("! nixith disable console", "refusing to stop the console")
        check("! nixith disable verify-package", "still selected through another boot dependency")
        check('busybox cmp /tmp/original "$src"')
        check("commands", "nixith edit", "nixith plan demo", "Installed  rg\n", "Offline only")
        check("nit systems", "\naarch64-linux\t6\nx86_64-linux\t6\n")
        check("nit show --system aarch64-linux jq", "system: aarch64-linux")
        check("nit show jq", "system: x86_64-linux")
        check("nixith plan demo", "+ jq", "start report")
        check("! command -v jq && test ! -e /run/report.log")
        # A regular client ignores the fault injection points in vm_system.py.
        check("NIXITH_INTERRUPT=packages /bin/nixith apply demo",
              "Package generation 2  Service generation 2")
        check("cat /run/report.log", "\n42\n")
        check("commands", "Installed  jq rg\n")
        check("nit verify", "generation 2 verified")
        check("nixith rollback", "Package generation 1  Service generation 1")
        check("! command -v jq && test -f /run/report.log")

        serial.send("nixith edit")
        serial.wait(b"system.nith", 10)
        serial.send(f":{packages}s/ripgrep/ripgrep, hello, tree/")
        serial.send(":wq")
        serial.wait(b"nixith> ", 10)
        check("nixith plan", "+ hello", "+ tree")
        check("nixith apply", "Service generation 1")
        check("commands", "Installed  hello rg tree\n")
        check('test "$(hello)" = "Hello, world!" && tree -i /etc/nixith/source | rg -q system.nith')
        check("nixith rollback", "Package generation 1  Service generation 1")
        check('! command -v hello && ! command -v tree && test "$console" = "$$"')
        check("nixith recover", "no pending change")
        check("commands", "Installed  rg\n")
        check('busybox cp /tmp/original "$src"')
        check("""echo 'service manual { exec = ["/bin/busybox", "sleep", "86400"] }' >>"$src" """)
        check("nixith enable manual", "Draft updated")
        check("nixith why --draft manual", "boot requires manual")
        check("nixith apply", "start manual")
        check("nixith ps manual", "manual\tup\t")
        check("nixith disable manual", "Draft updated")
        check("nixith apply", "stop manual")
        check("nixith ps manual", "manual\tdown\t-\tprocess")
        check("nixith rollback")
        check("nixith ps manual", "manual\tup\t")
        check('test "$console" = "$$"')
        serial.send("off")
        output, _ = child.communicate(timeout=18)
        require(not child.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in output,
                "unclean shutdown")
        require(entry.read_bytes() == before and not list(work.iterdir()), "unexpected host changes")
        print("PASS ordinary client, demo 42, editor, dynamic commands, rollback and no host edits"
              + (" via clean Fish" if fish else ""))
    except BaseException:
        print(serial.data[-1900:].decode(errors="replace"))
        raise
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            child.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fish", action="store_true", help="use fish -N and local tool links")
    args = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory() as work:
        exercise(Path(work), args.fish)
