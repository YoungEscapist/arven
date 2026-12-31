#!/usr/bin/env python3
"""Exercise live PID 1 service transitions in an ephemeral Linux 7.4 VM."""
import os
from pathlib import Path
import signal
import subprocess as sp
import tempfile

from boot import Serial


root = Path(__file__).resolve().parents[1]
preview = root / "preview"


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def exercise(work):
    env = {**os.environ, "TMPDIR": str(work)}
    for args in (["dinit"], ["iwc"], ["--network"], ["--check"], ["--config", "arbitrary.nith"]):
        result = sp.run([preview, "--live", *args], env=env, cwd=work, capture_output=True, timeout=5)
        require(result.returncode == 2 and b"--live" in result.stderr, (args, result.stderr))

    process = sp.Popen([preview, "tools", "--live"], cwd=work, env=env, start_new_session=True,
                       stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(process)

    def check(cmd, *needles):
        result = serial.command(cmd)
        for text in needles:
            require(text.encode() in result, (text, result))

    def stable(generation):
        check('test "$$" = "$console_pid" && test "$(pid console)" = "$console_pid"')
        check('test "$(busybox readlink /run/nith/current)" = generations/' + str(generation))
        check("svc status boot", "State: started")
        check("test ! -e /run/nith/transaction && test -z \"$(ls -d /run/candidate.* 2>/dev/null)\"")
        check("nit list | busybox cmp - /tmp/installed")

    try:
        bootlog = serial.wait(b"nixith> ", 60)
        require(b"Live Nith VM" in bootlog and b"NIXITH-TTY ninit " in bootlog, bootlog[-1000:])
        check('test "$(cat /proc/1/comm)" = ninit && test "$(uname -r)" = "7.4.0"')
        check('test "$(ls /sys/class/net)" = lo')
        check("commands", "live source", "live plan demo", "live rollback", "Offline only")
        check("! commands | grep -E -- '--network|nit install|nixith apply'")
        check("live help", "live edit", "live plan", "live apply", "live rollback", "live recover")
        check('test "$(live source)" = /etc/nixith/source/system.nith')
        check('cd /etc/nixith/source && cp services.nith /tmp/original && nit list >/tmp/installed')
        check('console_pid=$$; pid() { svc snapshot | busybox awk -v n="$1" \'$1==n {print $3}\'; }')
        stable(1)
        check("live plan demo", "stop boot", "start worker", "start boot")
        check('test -z "$(pid worker)"')
        stable(1)
        check("live apply demo", "generation 2 active")
        check('worker=$(pid worker); test "$worker" -gt 1 && test "$worker" != "$console_pid"')
        check('test "$(cat /proc/$worker/comm)" = busybox')
        check("live apply demo", "generation 2 unchanged")
        check('test "$(pid worker)" = "$worker" && busybox cmp services.nith /tmp/original')
        stable(2)
        check("live rollback", "generation 1 active")
        check('test -z "$(pid worker)" && test ! -e "/proc/$worker"')
        stable(1)

        # The console and boot check are deliberately protected by the wrapper.
        check("sed -i 's|/bin/console|/bin/false|' services.nith")
        check("! live apply", "stop console", "refusing to stop the active console")
        check("cp /tmp/original services.nith")
        check("sed -i 's|--no-config|--version|' services.nith")
        check("! live apply", "stop verify-package", "refusing to stop the active console")
        check("cp /tmp/original services.nith")
        check("sed -i 's/ripgrep, hello, fd, jq, tree/hello, ripgrep/' system.nith")
        check("! live apply", "only service changes")
        check("sed -i 's/hello, ripgrep/ripgrep, hello, fd, jq, tree/' system.nith")
        check("echo altered >>etc/motd")
        check("! live apply", "only service changes")
        check("sed -i '$d' etc/motd")
        check("sed -i 's/nixith-tools/not-my-host/' system.nith")
        check("! live apply", "only service changes")
        check("sed -i 's/not-my-host/nixith-tools/' system.nith")
        stable(1)

        check("sed -i 's/requires = \\[console\\]/requires = [console, task]/' services.nith")
        check("echo 'service task { type = oneshot exec = [\"/bin/false\"] }' >>services.nith")
        check("! live apply", "start task", "external effects")
        check("test -s /run/nith/failed")
        stable(1)
        check("sed -i 's|/bin/false|/bin/busybox\", \"true|' services.nith")
        check("live apply", "generation 4 active")
        check("svc status task", "State: started")
        stable(4)
        check("live rollback", "generation 1 active")
        check("live recover", "no pending transaction")
        stable(1)

        # The editable timer from the user guide must work as written.
        guide = (root / "docs/live.ru.md").read_text()
        example = guide.split("```nith\n", 1)[1].split("\n```", 1)[0]
        check("sed '/^target boot /d' /tmp/original >services.nith")
        for line in example.splitlines():
            check(f"echo '{line}' >>services.nith")
        check("live plan", "start timer")
        check("live apply", "generation 5 active")
        check("svc status timer", "State: started")
        stable(5)
        check("live rollback", "generation 1 active")
        check("live plan", "start timer")
        stable(1)
        serial.send("off")
        output, _ = process.communicate(timeout=18)
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in output,
                "unclean shutdown")
        require(not any(work.iterdir()), "temporary VM files survived")
        print("PASS ninit PID 1, same console PID, worker, guarded edits, failed service restore and rollback")
    except BaseException:
        print(serial.data[-1700:].decode(errors="replace"))
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=10)


if __name__ == "__main__":
    if not os.getuid():
        raise SystemExit("run as a normal user")
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
