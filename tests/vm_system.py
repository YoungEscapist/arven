#!/usr/bin/env python3
"""Check joint package and graph changes through a real ninit PID 1 on Linux 7.4."""
import argparse
import os
from pathlib import Path
import signal
import subprocess as sp
import tempfile

from boot import Serial, limit_clients


root = Path(__file__).resolve().parents[1]
preview = root / "preview"


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def exercise(work, limited=False):
    client = work / "nixith-interrupt"
    sp.run([os.environ.get("RUSTC", "rustc"), "--edition=2021", "-Dwarnings", "-O",
            "--cfg", "test_interrupts", root / "system/main.rs", "-o", client], check=True, timeout=90)
    env = {**os.environ, "NIXITH_CLIENT": str(client), "TMPDIR": str(work)}
    reject = sp.run([preview, "system", "--network"], cwd=work, env=env, capture_output=True, timeout=10)
    require(reject.returncode == 2, "network must not be enabled")

    process = sp.Popen([preview, "system"], cwd=work, env=env, start_new_session=True,
                       stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(process)

    def check(cmd, *needles):
        result = serial.command(cmd)
        for text in needles:
            require(text.encode() in result, (text, result))

    def stable(packages, graph):
        check("nixith status", f"Package generation {packages}  Service generation {graph}")
        check('test "$$" = "$console_pid" && test "$(pid console)" = "$console_pid"')
        check("svc status boot", "State: started")
        check("test ! -e /run/nith/transaction")
        check("nit verify", f"generation {packages} verified")

    def interrupt(phase, args="apply demo"):
        check(f"NIXITH_INTERRUPT={phase} /bin/nixith {args}; test $? = 86")
        check("! nixith apply", "pending change")
        check("! nixith rollback", "pending change")
        check("nixith status", "pending change")

    try:
        bootlog = serial.wait(b"nixith> ", 60)
        require(b"Nith system in RAM" in bootlog and b"NIXITH-TTY ninit " in bootlog, bootlog[-1000:])
        check('test "$(uname -r)" = "7.4.0" && test "$(ls /sys/class/net)" = lo')
        check('test "$(cat /proc/1/comm)" = ninit')
        if limited:
            limit_clients(serial)
        check('console_pid=$$; pid() { svc snapshot | busybox awk -v n="$1" \'$1==n {print $3}\'; }')
        check('cd /etc/nixith/source && test "$(nixith source)" = "$PWD/system.nith"')
        check("cp system.nith /tmp/base && nixith --help", "nixith plan", "nixith apply", "nixith recover")
        check("commands", "nixith source", "nixith plan demo", "nixith rollback", "Offline only")
        check("! commands | grep -E -- '--network|live apply|nit install|services[.]nith'")
        check("nixith why verify-package", "verify-package is required by boot",
              "boot requires console", "console requires verify-package")
        check("! nixith why report", "unknown unit")
        check("! nit install jq", "managed project")
        check("! nit switch 1", "managed project")
        check("! nit select nit.lock", "managed project")
        check("! nixith rollback", "no previous successful pair")
        check("nixith plan demo", "+ jq", "start report")
        check("! command -v jq && test ! -e /run/report.log")
        stable(1, 1)

        interrupt("begin")
        check("! nixith why verify-package", "pending change")
        check("nixith recover", "restored previous selections")
        stable(1, 1)
        interrupt("packages")
        check("jq --version && test ! -e /run/report.log")
        check("nixith recover", "restored previous selections")
        check("! command -v jq")
        stable(1, 1)
        interrupt("services")
        check("nixith recover", "finished committed change")
        check("nixith recover", "no pending change")
        check("svc status report", "State: started")
        check("nixith why report", "boot requires report")
        check("! nixith why --draft report", "unknown unit")
        check('test "$(cat /run/report.log)" = 42 && jq --version')
        stable(3, 2)
        check("nixith apply demo", "generation 3 unchanged", "generation 2 unchanged")
        check('test "$(wc -l </run/report.log)" = 1')
        check("nixith plan", "- jq", "stop report")
        interrupt("packages", "rollback")
        check("nixith recover", "restored previous selections")
        stable(3, 2)
        check("nixith rollback")
        check('! command -v jq && test -z "$(pid report)"')
        stable(1, 1)

        # A required oneshot fails after the package selection has changed.
        check("sed 's/\"-n\", \"6 \\* 7\"/\"-n\", \"-e\", \"false\"/' report.nith >system.nith")
        check("! nixith apply", "start report", "external effects", "restored previous selections")
        check('! command -v jq && test -z "$(pid report)"')
        stable(1, 1)
        # A failed transition must not erase the previous successful rollback pair.
        check("nixith rollback")
        stable(3, 2)
        check("nixith rollback")
        stable(1, 1)

        for edit, message in (("s|/bin/console|/bin/false|", "refusing to stop the console"),
                              ("s/\\[ripgrep\\]/[ripgrep, busybox]/", "not on the offline medium"),
                              ("s/hostname = \"nixith\"/hostname = \"other\"/", "outside packages"),
                              ("s/\\[ripgrep\\]/[hello]/", "absent from lock")):
            check(f"sed '{edit}' /tmp/base >system.nith")
            check("! nixith apply", message)
        stable(1, 1)

        # Service-only and package-only changes have independent generation numbers.
        check("sed 's/requires = \\[console\\]/requires = [console, timer]/' /tmp/base >system.nith")
        check("echo 'service timer { exec = [\"/bin/busybox\", \"sleep\", \"3600\"] }' >>system.nith")
        check("nixith why --draft timer", "boot requires timer")
        check("! nixith why timer", "unknown unit")
        check("nixith apply", "start timer")
        check("nixith why timer", "boot requires timer")
        stable(1, 4)
        check("nixith rollback")
        stable(1, 1)
        check("sed 's/\\[ripgrep\\]/[ripgrep, hello]/' /tmp/base >system.nith")
        check("nixith apply", "+ hello")
        check('test "$(hello)" = "Hello, world!"')
        stable(5, 1)
        check("sed 's/\\[ripgrep\\]/[ripgrep, tree]/' /tmp/base >system.nith")
        check("nixith plan", "- hello", "+ tree")
        check("mv /etc/nit/archives /tmp/archives")
        check("! nixith apply", "restored previous selections")
        stable(5, 1)
        check("mv /tmp/archives /etc/nit/archives")
        check("nixith apply", "- hello", "+ tree")
        check("! command -v hello && tree --version")
        stable(6, 1)
        check("nixith rollback")
        check("! command -v tree && hello")
        stable(5, 1)
        check("cp /tmp/base system.nith && nixith apply")
        check("! command -v hello")
        stable(7, 1)

        # Pause a child at the entry to nit select. Even if its parent is
        # killed, this helper must keep the system lock until it exits.
        check("mv /bin/nit /bin/nit.real")
        check("echo '#!/bin/sh' >/bin/nit")
        check("echo 'if [ \"$1\" = select ]; then echo $$ >/tmp/nit-child; "
              "while [ ! -f /tmp/release ]; do busybox sleep 0.02; done; fi' >>/bin/nit")
        check("echo 'exec /bin/nit.real \"$@\"' >>/bin/nit && busybox chmod +x /bin/nit")
        check("/bin/nixith apply demo >/tmp/owner-output 2>&1 & owner=$!; test \"$owner\" -gt 1")
        check("while ! test -s /tmp/nit-child; do kill -0 \"$owner\" || break; busybox sleep 0.02; done; "
              "child=$(cat /tmp/nit-child); test \"$child\" -gt 1")
        check('test "$(awk \'/^PPid:/{print $2}\' /proc/$child/status)" = "$owner"')
        check('test "$(busybox readlink /proc/$child/fd/0)" = /run/nixith-system')
        check("kill -KILL \"$owner\"; wait \"$owner\"; test $? = 137 && kill -0 \"$child\"")
        check("! nixith recover", "another system change is running")
        check("touch /tmp/release; while test -d /proc/$child; do busybox sleep 0.02; done")
        check("mv /bin/nit.real /bin/nit")
        check("test -x /profile/bin/jq")
        check("nixith recover", "restored previous selections")
        stable(7, 1)

        # Restore the old package profile before asking ninit to restart an
        # old command that resolves a binary via the mutable /profile link.
        check("sed -e 's/\\[ripgrep\\]/[ripgrep, hello]/' "
              "-e 's/requires = \\[console\\]/requires = [console, legacy]/' /tmp/base >system.nith")
        check("echo 'service legacy { type = oneshot exec = [\"/profile/bin/hello\"] "
              "log = \"/run/legacy.log\" }' >>system.nith")
        check("nixith apply", "start legacy")
        check("svc status legacy", "State: started")
        stable(9, 5)
        check("sed -i -e 's/ripgrep, hello/ripgrep/' -e 's|/profile/bin/hello|/bin/false|' system.nith")
        check("! nixith apply", "start legacy", "restored previous selections")
        check("svc status legacy", "State: started")
        check('test "$(grep -c Hello /run/legacy.log)" = 2')
        check("nixith recover", "no pending change")
        stable(9, 5)
        check("nixith rollback")
        stable(7, 1)
        serial.send("off")
        output, _ = process.communicate(timeout=18)
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in output,
                "unclean shutdown")
        require(set(work.iterdir()) == {client}, "temporary VM files survived")
        print("PASS joint changes, interrupted writers, orphan helper lock, legacy path restore and pair rollback")
    except BaseException:
        print(serial.data[-2100:].decode(errors="replace"))
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=10)


if __name__ == "__main__":
    if not os.getuid():
        raise SystemExit("run as a normal user")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limited", action="store_true", help="limit each client to 24 MiB of address space")
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp), parser.parse_args().limited)
