#!/usr/bin/env python3
"""Check VM generations from a different cwd, with a private state and no network."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess as sp
import tempfile

from boot import Serial

root = Path(__file__).resolve().parents[1]


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def boot_selected(command, options):
    process = sp.Popen([*command, "run"], **options, stdin=sp.PIPE, stdout=sp.PIPE,
                       stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(process)
    try:
        serial.wait(b"nixith> ", timeout=60)
        serial.wait_boot()
        serial.command('test "$(uname -r)" = 7.4.0')
        serial.command('test "$(cat /proc/1/comm)" = ninit')
        serial.command('test "$(hostname)" = vm-test-b')
        serial.command('test "$(hello)" = "Hello, world!"')
        serial.command('test "$(ls /sys/class/net)" = lo')
        serial.send("off")
        output, _ = process.communicate(timeout=18)
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output, "unclean shutdown")
    except BaseException:
        print(serial.data[-1000:].decode(errors="replace"))
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=10)


def exercise(work):
    state = work / "state"
    command = [root / "nixith-vm", "--state", state]
    env = {"HOME": os.environ["HOME"], "PATH": os.environ["PATH"], "TMPDIR": str(work)}
    options = dict(cwd=root.parent, env=env)

    def run(*args, reject=False, error=None):
        result = sp.run([*command, *args], **options, capture_output=True, text=True, timeout=60)
        require(result.returncode > 0 if reject else result.returncode == 0,
                (args, result.returncode, result.stdout, result.stderr))
        if error:
            require(reject and error in result.stderr, (args, result.stderr))
        return result.stdout

    def selected(number, count):
        listing = run("generations")
        rows = re.findall(r"^([* ]) (\d+) ", listing, re.M)
        expected = [("*" if n == number else " ", str(n)) for n in range(1, count + 1)]
        require(sorted(rows) == sorted(expected), listing)
        status = run("status")
        host = "vm-test-a" if number == 1 else "vm-test-b"
        require(all(s in status for s in (host, "Linux 7.4.0", "PID 1", "ninit", "ripgrep")), status)
        require(("hello" in status) == (number == 2), status)
        require(run("source").splitlines() == [str(entry)], "wrong generation source")

    configs = root / "configs/console"
    project = work / "my config"
    shutil.copytree(configs, project)
    entry = project / "ninit.nith"
    relative = os.path.relpath(entry, root.parent)
    initial = entry.read_text().replace('hostname = "nixith"', 'hostname = "vm-test-a"')
    entry.write_text(initial)
    require(run("source").splitlines() == [str(configs / "apps.nith")], "wrong default source")
    run("plan", relative)
    require(not os.path.lexists(state), "plan created state")
    run("apply", relative)
    selected(1, 1)
    run("rollback", reject=True, error="no previous generation")
    run("rollback", "0", reject=True, error="unknown generation number")
    run("diff", reject=True, error="two saved generations")
    require("Changed  none" in run("diff", "1"), "same generation should not change")

    entry.write_text(initial.replace("vm-test-a", "vm-test-b").replace('"nit.lock"', '"apps.lock"'))
    services = project / "services.nith"
    services.write_text(services.read_text().replace("requires = [console]", "requires = [console, ready]") +
                        '\nservice ready { type = oneshot after = [console] '
                        'exec = ["/bin/busybox", "sleep", "0.65"] log = "/run/private-argument" }\n')
    plan = run("plan")
    require(all(s in plan for s in ("etc/hostname", "packages", "+ hello", "+ ready", "start ready")), plan)
    require("private-argument" not in plan and "stop console" not in plan, plan)
    selected(1, 1)
    run("apply")
    selected(2, 2)
    run("apply")
    selected(2, 2)

    # A syntactically valid configuration can still fail before reaching a tty.
    index = state / "state.json"
    previous = index.read_bytes()
    contents = set(state.iterdir())
    valid = services.read_text()
    services.write_text(valid.replace('"sleep", "0.65"', '"false"'))
    run("apply", reject=True)
    require(index.read_bytes() == previous and set(state.iterdir()) == contents,
            "a failed required service published a generation")
    services.write_text(valid.replace('exec = ["/bin/console"]', 'exec = ["/bin/off"]'))
    run("apply", reject=True, error="VM shutdown before")
    require(index.read_bytes() == previous and set(state.iterdir()) == contents, "failed boot published")
    selected(2, 2)

    # Rollback and run must use the saved image even while its source is invalid.
    entry.write_text("system {")
    run("apply", reject=True)
    require(run("diff") == run("diff", "1", "2"), "wrong default direction")
    after = run("diff", "1")
    require(all(s in after for s in ("Generation 2 -> 1", "- ready", "- hello", "stop ready")), after)
    require("private-argument" not in after, after)
    run("diff", "0", "1", reject=True, error="unknown generation")
    run("diff", "1", "2", "1", reject=True, error="two saved generations")
    selected(2, 2)
    run("rollback")
    selected(1, 2)
    run("rollback", "2")
    selected(2, 2)
    boot_selected(command, options)
    selected(2, 2)
    # The previously valid target is now damaged. Refuse before even starting QEMU.
    saved = index.read_bytes()
    histories = json.loads(saved)["entries"]
    lock = state / histories[0]["digest"] / "nit.lock"
    lock.chmod(0o600)
    lock.write_bytes(b"damaged")
    run("rollback", reject=True, error="hash mismatch")
    run("diff", "1", reject=True, error="hash mismatch")
    require(index.read_bytes() == saved, "damaged rollback target selected")
    selected(2, 2)
    manifest = state / histories[1]["digest"] / "generation.json"
    manifest.chmod(0o600)
    manifest.write_bytes(manifest.read_bytes() + b" ")
    run("run", reject=True, error="manifest changed")
    print("PASS VM plan, saved diffs, apply, idempotence, failed boot, rollback, offline run and tamper rejection")


if __name__ == "__main__":
    if not os.getuid():
        raise SystemExit("run as a normal user")
    with tempfile.TemporaryDirectory() as work:
        exercise(Path(work).resolve())
