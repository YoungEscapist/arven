#!/usr/bin/env python3
"""Resume only a reviewed Nith profile in a selected home generation on Linux 7.4."""
import argparse
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import tempfile

from home_wire import record, snapshot as saved_files
from tools import home_store
from vm_home import Serial, arm, machine, require, root, snapshot
from vm_profile_boot import check_startup, standalone_inputs
from vm_profile_tools import sha
from vm_user import unprivileged
from vm_user_packages import lines, services


def launcher(work, arch, archive, standalone):
    native = arch == "aarch64"
    binary = shutil.which(arm.local_qemu(root) if native else os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, f"set QEMU for {arch}")
    folder = work / arch
    empty = folder / "empty"
    empty.mkdir(parents=True)
    env = dict(HOME=str(empty), TMPDIR=str(empty))
    if standalone:
        bundle, tools = standalone_inputs(folder, archive, binary, arch)
        require(sha(bundle) == sha(archive), "inconsistent trusted archive copy")
        command = [sys.executable, "-I", bundle]
        env["PATH"] = str(tools)
    else:
        bundle = archive
        command = [sys.executable, root / "preview", "user"]
        if archive is not None:
            command += ["--archive", archive]
        env = dict(os.environ, **env, PYTHONDONTWRITEBYTECODE="1")
        env["QEMU_AARCH64" if native else "QEMU"] = str(Path(binary).absolute())
    return command, env, empty, bundle


@contextmanager
def guest(launch, arch, store, reviewed, generation, *, resume=False, failure=False):
    base, env, empty, bundle = launch
    command = [*base, "--system", arch + "-linux", "--home", store]
    if resume:
        command += ["--restore", str(generation), "--resume-profile", reviewed]
    else:
        if bundle is None:
            command.append("--packages")
        if not generation:
            command += ["--config", reviewed]
    proc = sp.Popen(command, cwd=empty, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        log = serial.wait(b"nixith> ", timeout=240)
        check_startup(log, "failed" if failure else "happy" if resume else "manual")
        pid = machine(proc, arch, store, config=reviewed)
        if bundle is not None:
            require(os.fsencode(bundle) not in Path(f"/proc/{pid}/cmdline").read_bytes(),
                    "archive path passed to QEMU")
        serial.wait_boot(timeout=90)
        check = serial.command
        check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(cat /proc/1/comm)" = ninit')
        check('test "$PWD" = /home/demo && test "$(nixith source)" = "$PWD/profile.nith"')
        check('test "$(ls /sys/class/net)" = lo && test -c /dev/vport0p1 && test ! -w /dev/vport0p1')
        check("test ! -w /run/ninitctl && test ! -w /profile/nit.lock && test ! -e /profile/bin/jq")
        check("personal=/run/user/1000/nit/profile")
        check(f'test "$(busybox head -n1 "$personal/nit.lock" | busybox cut -f4)" = {arch}-linux')
        status = check("home status")
        require(f"Loaded generation {generation} (".encode() in status and b"No pending snapshot." in status, status)
        unprivileged(check("cat /proc/$$/status"))
        yield check
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in serial.data + output,
                output[-1500:])
        require(not any(empty.iterdir()), "unexpected files on the host")
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)


def draft(check, expected):
    digest = hashlib.sha256(expected).hexdigest()
    require(lines(check, "busybox sha256sum profile.nith") == [digest + "  profile.nith"], "draft differs")
    services(check)
    check("! command -v jq && test ! -e report.log")
    check('busybox cmp "$personal/nit.lock" /profile/nit.lock')


def resumed(check, original):
    check('test "$(cat note)" = first && test "$(busybox stat -c %u:%a note)" = 1000:600')
    check('test "$(command -v jq)" = "$personal/bin/jq" && jq --version')
    check("nit verify", timeout=180)
    worker = services(check, report=True)
    unprivileged(check(f"cat /proc/{worker}/status"))
    check('test "$(cat report.log)" = 42 && test "$(busybox stat -c %u report.log)" = 1000')
    check("nixith apply", timeout=180)
    services(check, worker, report=True)
    check('test "$(cat report.log)" = 42 && test "$(wc -l <report.log)" = 1')
    check("nixith rollback", timeout=180)
    services(check, worker)
    check("busybox rm report.log")
    draft(check, original)


def recovery(work, archive, standalone):
    # A reviewed script can still fail after packages were activated.
    store = work / "failed session"
    reviewed = work / "reviewed.nith"
    original = (root / "configs/user/report.nith").read_bytes().replace(b"pkg:jq/jq", b"/bin/false")
    reviewed.write_bytes(original)
    reviewed.chmod(0o600)
    with home_store.Store(store) as session:
        session.publish(saved_files(record(b"note", b"preserve"), record(b"profile.nith", original)))
    before = snapshot(store)
    x86 = launcher(work, "x86_64", archive, standalone)
    with guest(x86, "x86_64", store, reviewed, 1, resume=True, failure=True) as check:
        check('test "$(cat note)" = preserve && ! command -v jq && test ! -s report.log')
        require(b"no pending change" in check("nixith recover"), "unresolved session")
        check('busybox cmp "$personal/nit.lock" /profile/nit.lock && ! svc status report')
        worker = services(check)
        check("nixith apply demo", timeout=180)
        check('test "$(cat report.log)" = 42')
        services(check, worker, report=True)
        check("nixith rollback", timeout=180)
        check("busybox rm report.log")
        draft(check, original)
    require(before == snapshot(store) and reviewed.read_bytes() == original, "failure modified host inputs")
    print("PASS failed reviewed service restored both selections, preserved saved files and left a working console")


def exercise(work, archive, standalone):
    digest = sha(archive) if archive else None
    store = work / "personal versions"
    reviewed = work / "проверенный профиль.nith"
    original = b"# reviewed on the host\r\n" + (root / "configs/user/report.nith").read_bytes()
    reviewed.write_bytes(original)
    reviewed.chmod(0o600)
    x86 = launcher(work, "x86_64", archive, standalone)
    with guest(x86, "x86_64", store, reviewed, 0) as check:
        draft(check, original)
        check("echo first >note && busybox chmod 600 note")
        check("home save", timeout=90)
        require(not os.path.lexists(store), "first generation published before shutdown")
    first = snapshot(store)

    native = launcher(work, "aarch64", archive, standalone)
    with guest(native, "aarch64", store, reviewed, 1, resume=True) as check:
        resumed(check, original)
        check("echo second >note && echo '# changed in ARM64' >>profile.nith")
        check("home save", timeout=90)
        require(snapshot(store) == first, "history changed before shutdown")
    second = snapshot(store)
    require(first.items() < second.items() and len(second) == len(first) + 1, "expected exactly one new generation")

    # The latest draft has the same services but different bytes. Plain --home
    # never activates it. Selecting generation 1 must bind both files to it.
    with guest(x86, "x86_64", store, reviewed, 2) as check:
        draft(check, original + b"# changed in ARM64\n")
        check('test "$(cat note)" = second')
    require(snapshot(store) == second, "ordinary login wrote an unrequested generation")
    with guest(x86, "x86_64", store, reviewed, 1, resume=True) as check:
        resumed(check, original)
    require(snapshot(store) == second, "resuming an older generation rewrote history")
    require(reviewed.read_bytes() == original, "reviewed file changed")
    if archive:
        require(digest == sha(archive) == sha(x86[3]) == sha(native[3]), "archive changed")
    print("PASS reviewed profile across x86-64 and ARM64, report 42 once, rollback, draft-only latest and pinned home")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--standalone", action="store_true", help="run a trusted --archive using isolated Python")
    parser.add_argument("--recovery", action="store_true", help="test a failed reviewed service and recovery")
    opt = parser.parse_args()
    if opt.standalone and not opt.archive:
        parser.error("--standalone requires a trusted --archive")
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith resume profile ") as tmp:
        test = recovery if opt.recovery else exercise
        test(Path(tmp).resolve(), opt.archive.absolute() if opt.archive else None, opt.standalone)
