#!/usr/bin/env python3
"""Compare the active and proposed boot graphs in a personal 7.4 guest."""
import argparse
import os
from pathlib import Path
import tempfile

from vm_profile_session import arm, guest, require
from vm_profile_tools import sha
from vm_user_packages import services


def exercise(check):
    worker = services(check)
    check("nixith why boot", "boot is the startup target")
    check("nixith why worker", "worker is required by boot", "boot requires worker")
    check("svc snapshot >/tmp/svc && nit list >/tmp/pkgs")
    for args in ("", "--draft", "--draft worker extra", "--bad worker", "worker extra"):
        check(f"! nixith why {args}", "try nixith --help")
    check("! nixith why report", "unknown unit")
    check("busybox cp /etc/nixith/user/report.nith profile.nith")
    check("nixith why --draft report", "report is required by boot", "boot requires report")
    check("! nixith why report", "unknown unit")
    check(r"busybox sed -i 's/requires = \[worker, report\]/requires = [worker] wants = [report]/' profile.nith")
    check("echo 'service manual { exec = [\"/bin/false\", \"PRIVATE_ARGUMENT\"] after = [worker] }' >>profile.nith")
    check("busybox cp profile.nith /tmp/declared")
    check("nixith why --draft report", "report is optional at boot", "boot wants report")
    out = check("nixith why --draft manual", "manual is outside the boot transaction",
                "manual after worker (order only)")
    require(b"PRIVATE_ARGUMENT" not in out and b"/bin/false" not in out, out)
    check("busybox cmp /tmp/declared profile.nith && test ! -e report.log && ! command -v jq")
    check("svc snapshot | busybox cmp /tmp/svc - && nit list | busybox cmp /tmp/pkgs -")
    services(check, worker)
    check("nixith apply", "start report")
    check('test "$(cat report.log)" = 42')
    check("nixith why report", "boot wants report")
    check("nixith why manual", "outside the boot transaction")
    check("echo 'broken private draft' >profile.nith && nixith why worker", "boot requires worker")
    check("! nixith why --draft worker")
    check("nixith why report", "boot wants report")
    check("nixith rollback")
    check("! nixith why report", "unknown unit")
    check("nixith why worker", "boot requires worker")
    services(check, worker)
    check('test "$(cat profile.nith)" = "broken private draft" && ! command -v jq')
    print("PASS declared boot dependencies, optional and order-only links, broken draft, stable worker and rollback")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="test a trusted portable archive instead of local profile layers")
    parser.add_argument("--system", choices=("x86_64-linux", arm.TARGET), default="x86_64-linux")
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    archive = opt.archive.absolute() if opt.archive else None
    before = sha(archive) if archive else None
    with tempfile.TemporaryDirectory(prefix="why test ") as tmp:
        work = Path(tmp).resolve() / "empty"
        work.mkdir()
        with guest(work, opt.system, archive=archive) as check:
            exercise(check)
    if archive:
        require(before == sha(archive), "the test modified the portable archive")
