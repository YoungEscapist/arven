#!/usr/bin/env python3
"""Interrupt the user transaction at each commit boundary in a disposable x86-64 VM."""
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

from vm_profile_session import guest, root
from vm_user import require


def exercise(check):
    check('worker() { svc snapshot | busybox awk \'$1=="worker"{print $3}\'; }')
    check('pid=$(worker) && test "$pid" -gt 1 && cp /profile/nit.lock /tmp/system')
    check("cp profile.nith /tmp/original")

    def stable(packages, graph):
        check("nixith status", f"Package generation {packages}  Service generation {graph}")
        check('test "$(worker)" = "$pid" && test ! -e "$XDG_RUNTIME_DIR/ninit-demo/transaction"')
        check("svc status boot", "State: started")
        check("nit verify", f"generation {packages} verified")
        check("busybox cmp /tmp/system /profile/nit.lock && test ! -e /profile/bin/jq")

    def stop(point, verb="apply demo"):
        check(f"NIXITH_INTERRUPT={point} /bin/nixith {verb}; test $? = 86")
        for action in ("apply", "rollback", "add fd", "enable worker", "disable worker"):
            check(f"! nixith {action}", "pending change")
        check("nixith status", "pending change")
        check("nixith ps worker", "worker\tup\t")

    stable(1, 1)
    stop("begin")
    check("nixith recover", "restored previous selections")
    stable(1, 1)
    stop("packages")
    check("jq --version && test ! -e report.log")
    check("nixith recover", "restored previous selections")
    check("! command -v jq")
    stable(1, 1)
    stop("services")
    check("nixith recover", "finished committed change")
    stable(3, 2)
    check('test "$(cat report.log)" = 42 && jq --version')
    stop("packages", "rollback")
    check("! command -v jq")
    check("nixith recover", "restored previous selections")
    stable(3, 2)
    stop("services", "rollback")
    check("nixith recover", "finished committed change")
    stable(1, 1)
    check("nixith recover", "no pending change")
    check("busybox cmp /tmp/original profile.nith && ! command -v jq")
    # A service can fail after installation. Keep its failure visible and
    # roll both selections back before allowing an unrelated change.
    check("sed 's|pkg:jq/jq|/bin/false|' /etc/nixith/user/report.nith >profile.nith")
    check("! nixith apply", "restored previous selections")
    stable(1, 1)
    check("! command -v jq && ! svc status report")
    # A user must not be able to replace a different file through a symlink.
    check("rm profile.nith && busybox ln -s /tmp/original profile.nith")
    check("! nixith add tree")
    check("! nixith disable worker")
    check("! nixith apply")
    check("busybox cmp /tmp/original /etc/nixith/user/profile.nith")
    stable(1, 1)
    print("PASS five interrupted changes, service failure, unchanged system, worker and draft symlink refusal")


def build(work):
    base = os.environ.get("NIXITH_USER", root / "build/user")
    # The interrupt client is compiled from source. Pair it with a current
    # compiler even when the ordinary preview still uses a previous build.
    compiler = Path(os.environ.get("NITH_PROFILE_HOST", root / "build/nith-profile-host"))
    nit = os.environ.get("NIXITH_PROFILE_NIT", root.parent / "nit-next/target/user-profile/release/nit")
    programs = work / "test-clients"
    programs.mkdir()
    shutil.copyfile(compiler, programs / "nith")
    (programs / "nith").chmod(0o700)
    sp.run([os.environ.get("RUSTC", "rustc"), "--edition=2021", "-Dwarnings", "-O",
            "--cfg", "user_profile", "--cfg", "test_interrupts", root / "system/main.rs",
            "-o", programs / "nixith"], check=True, timeout=90)
    layer = work / "test-layer"
    sp.run([sys.executable, root / "tools/make_user_profile.py", layer, "--system", "x86_64-linux",
            "--base", base, "--programs", programs, "--compiler", programs / "nith", "--nit", nit],
           check=True, timeout=120)
    return layer


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith-profile-recovery-") as tmp:
        work = Path(tmp).resolve()
        layer = build(work)
        empty = work / "empty"
        empty.mkdir()
        with guest(empty, layer=layer) as check:
            exercise(check)
