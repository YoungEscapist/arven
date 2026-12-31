#!/usr/bin/env python3
"""Exercise declarative autostart, manual overrides and rollback in an offline 7.4 guest."""
import argparse
import os
from pathlib import Path
import tempfile

from vm_profile_session import arm, guest, require, root
from vm_profile_tools import sha
from vm_user_packages import services


HEADER = b"SERVICE\tSTATE\tPID\tTYPE"
OUTSIDE = "report is outside the boot transaction"
REQUIRED = "boot requires report"
COMMENTS = ("# Личный профиль", "# keep this edge comment", "# end of boot")


def draft(path):
    source = (root / "configs/user/report.nith").read_text()
    original = "target boot { requires = [worker, report] }"
    require(source.count(original) == 1, "unexpected report example")
    target = ("target boot { requires = [worker, " + COMMENTS[1] + "\n"
              "    report] } " + COMMENTS[2])
    path.write_bytes((COMMENTS[0] + "\n" + source.replace(original, target)).replace("\n", "\r\n").encode())
    path.chmod(0o600)


def exercise(check, digest):
    worker = services(check)
    process = f"worker\tup\t{worker}\tprocess".encode()

    def table(command):
        return check(command).partition(b"\n")[2].partition(b"__RESULT_0\n")[0].splitlines()

    def state(up):
        report = b"report\t" + (b"up" if up else b"down") + b"\t-\tscripted"
        rows = table("nixith ps")
        require(len(rows) == 4 and rows[0] == HEADER
                and set(rows[1:]) == {process, report, b"boot\tup\t-\tinternal"}, rows)
        require(table("nixith ps report") == [HEADER, report], "wrong filtered service state")
        check("svc status report", "State: started" if up else "State: stopped")
        check("nit list | busybox cmp /tmp/packages -")

    def change(*steps):
        for command in ("nixith plan", "nixith apply"):
            output = check(command)
            actual = [line.decode() for line in output.splitlines() if line.startswith((b"stop ", b"start ", b"rescan"))]
            require(actual == list(steps), (command, output))

    def comments():
        text = check("cat profile.nith")
        require(all(text.count(marker.encode()) == 1 for marker in COMMENTS), text)

    check("busybox sha256sum profile.nith", digest)
    require(table("nixith ps worker") == [HEADER, process], "wrong worker PID")
    check("! nixith ps report", "unknown unit")
    check("nixith why --draft report", REQUIRED)
    check("nixith apply", "+ jq", "start report")
    check('test "$(cat report.log)" = 42 && nit list >/tmp/packages')
    state(True)

    # Editing changes only the draft, even when the last direct edge goes away.
    check("svc snapshot >/tmp/services")
    check("nixith disable report", "Draft updated")
    check("nixith disable report", "Draft unchanged")
    comments()
    check("nixith why --draft report", OUTSIDE)
    check("nixith why report", REQUIRED)
    check("svc snapshot | busybox cmp /tmp/services -")
    check("busybox cp profile.nith /tmp/disabled")
    change("stop boot", "stop report", "rescan", "start boot")
    state(False)
    check("nixith why report", OUTSIDE)

    # A manual start changes the live state, not the selected boot graph.
    check("svc start report")
    state(True)
    check("nixith why report", OUTSIDE)
    change("stop report")
    state(False)
    check("busybox cmp /tmp/disabled profile.nith")

    check("svc snapshot >/tmp/services")
    check("nixith enable report", "Draft updated")
    check("nixith enable report", "Draft unchanged")
    comments()
    check("nixith why --draft report", REQUIRED)
    check("nixith why report", OUTSIDE)
    check("svc snapshot | busybox cmp /tmp/services -")
    check("busybox cp profile.nith /tmp/enabled")
    change("stop boot", "rescan", "start report", "start boot")
    state(True)
    check("nixith why report", REQUIRED)
    check("nixith rollback")
    state(False)
    check("nixith why report", OUTSIDE)
    check("nixith why --draft report", REQUIRED)
    check("busybox cmp /tmp/enabled profile.nith")

    # Removing a direct edge would still leave report reachable through worker.
    check("svc snapshot >/tmp/services")
    check("busybox sed 's/^service worker {/service worker { requires = [report]/' /tmp/disabled >profile.nith")
    check("nixith why --draft report", "boot requires worker", "worker requires report")
    check("nixith enable report", "Draft updated")
    check("busybox cp profile.nith /tmp/indirect")
    check("! nixith disable report", "still selected through another boot dependency")
    check("busybox cmp /tmp/indirect profile.nith")
    check("! nixith disable worker unknown")
    check("busybox cmp /tmp/indirect profile.nith")
    check("svc snapshot | busybox cmp /tmp/services -")
    state(False)
    print("PASS autostart, comments, stable worker PID, manual start, rollback and indirect dependency refusal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="test a trusted portable archive instead of local profile layers")
    parser.add_argument("--system", choices=("x86_64-linux", arm.TARGET), default="x86_64-linux")
    parser.add_argument("--tcg", action="store_true")
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    archive = opt.archive.absolute() if opt.archive else None
    before = sha(archive) if archive else None
    with tempfile.TemporaryDirectory(prefix="autostart test ") as tmp:
        base = Path(tmp).resolve()
        work = base / "empty"
        work.mkdir()
        config = base / "profile.nith"
        draft(config)
        original = sha(config)
        with guest(work, opt.system, tcg=opt.tcg, archive=archive, config=config) as check:
            exercise(check, original)
        require(sha(config) == original, "the guest changed the host draft")
    if archive:
        require(before == sha(archive), "the test modified the portable archive")
