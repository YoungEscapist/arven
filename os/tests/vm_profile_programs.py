#!/usr/bin/env python3
"""Check personal service entry points before any package or service change in a Linux 7.4 VM."""
import argparse
import os
from pathlib import Path
import tempfile

from vm_profile_session import arm, guest, require
from vm_profile_tools import sha
from vm_user_packages import services


def exercise(check):
    check('example=/etc/nixith/user/report.nith && test -r "$example"')
    check('personal=/run/user/1000/nit/profile && busybox cp "$personal/nit.lock" /tmp/base')
    check('busybox cp /profile/nit.lock /tmp/system && nit list >/tmp/installed && svc snapshot >/tmp/services')
    worker = services(check)

    def untouched():
        check("busybox cmp /tmp/draft profile.nith && test ! -e report.log && ! command -v jq")
        check('busybox cmp "$personal/nit.lock" /tmp/base && busybox cmp /profile/nit.lock /tmp/system')
        check("svc snapshot | busybox cmp /tmp/services - && nit list | busybox cmp /tmp/installed -")
        services(check, worker)
        check("nixith status", "Package generation 1  Service generation 1")
        check("nixith recover", "no pending change")

    def rejected(phase):
        check("busybox cp profile.nith /tmp/draft")
        for action in ("plan", "apply", "add tree"):
            response = check(f"! nixith {action}", f"{phase}: missing or non-executable guest program")
            for marker in (b"PRIVATE_ARGUMENT", b"6 * 7", b"+ jq", b"start report", b"restored previous"):
                require(marker not in response, response)
        untouched()

    # jq is available, but this binary is absent from its output. Also try
    # a real file without execute permission and a directory with search access.
    for path in ("pkg:jq/no-such-program", "/etc/passwd", "/bin"):
        check(f"""busybox sed 's|pkg:jq/jq|{path}|' "$example" >profile.nith""")
        rejected("report exec")

    # The boot target does not start idle. Its stop command must still be checked.
    check('busybox cp "$example" profile.nith')
    idle = ('service idle { type = oneshot exec = ["/bin/sh"] '
            'stop_exec = ["pkg:jq/gone", "PRIVATE_ARGUMENT"] }')
    check(f"echo '{idle}' >>profile.nith")
    rejected("idle stop_exec")

    check("""busybox sed 's|pkg:jq/jq|/home/demo/PRIVATE_ARGUMENT|' "$example" >profile.nith""")
    check("busybox cp profile.nith /tmp/draft")
    response = check("nixith plan", "Check in the guest: report exec", "+ jq", "start report")
    require(b"PRIVATE_ARGUMENT" not in response, response)
    untouched()

    check('busybox cp "$example" profile.nith && busybox cp profile.nith /tmp/draft')
    check("nixith plan", "+ jq", "start report")
    untouched()
    check("nixith apply", "start report")
    services(check, worker, report=True)
    check("nixith status", "Package generation 2  Service generation 2")
    check('test "$(cat report.log)" = 42 && test "$(wc -l <report.log)" = 1 && jq --version')
    check("nixith rollback")
    services(check, worker)
    check("nixith status", "Package generation 1  Service generation 1")
    check('busybox cmp "$personal/nit.lock" /tmp/base && busybox cmp /profile/nit.lock /tmp/system')
    check("busybox cmp /tmp/draft profile.nith && ! command -v jq && ! svc status report")
    check("nixith recover", "no pending change")
    print("PASS start and inactive stop checks, deferred private path, stable worker, report 42 and rollback")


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
    with tempfile.TemporaryDirectory(prefix="profile program checks ") as tmp:
        work = Path(tmp).resolve() / "empty"
        work.mkdir()
        with guest(work, opt.system, tcg=opt.tcg, archive=archive) as check:
            exercise(check)
    if archive:
        require(before == sha(archive), "archive was modified")
