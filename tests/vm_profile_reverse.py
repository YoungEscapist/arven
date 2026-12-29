#!/usr/bin/env python3
"""Move a draft with a new service from ARM64 to x86-64, including a failed offline build."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import tempfile
import zipfile

from vm_home import guest, require, root, snapshot
from vm_profile_request import discover, missing, sha
from vm_user_packages import services


PRIVATE = "personal-benchmark-d671cc42"
SERVICE = ('service report { type = oneshot exec = ["pkg:hyperfine/hyperfine", "--version"] '
           'log = "/home/demo/report.log" }')


def request(check):
    discover(check, "aarch64")
    pid = services(check)
    check("nixith request hyperfine", timeout=90)
    missing(check, "hyperfine")
    check(f"echo '# {PRIVATE}' >>profile.nith")
    check(f"echo '{SERVICE}' >>profile.nith")
    check(r"busybox sed -i 's/requires = \[worker\]/requires = [worker, report]/' profile.nith")
    check("! nixith apply", timeout=90)
    check("! command -v hyperfine && test ! -e report.log")
    services(check, pid)
    check("home save")


def rebuild(store, work):
    archive = work / "personal tools.pyz"
    unknown = work / "no records"
    env = dict(os.environ, HOME=str(work), TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")
    flags = ["--home", store, "--restore", "1", "--no-nix"]

    def invoke(*args, isolated=False, expected=0):
        result = sp.run([root / "nixith-vm", *args, *flags], cwd=work, stdin=sp.DEVNULL,
                        env=dict(env, NIXITH_CATALOGS=str(unknown)) if isolated else env,
                        capture_output=True, timeout=300)
        require(result.returncode == expected and b"Traceback" not in result.stderr, result.stderr)
        require(PRIVATE.encode() not in result.stdout + result.stderr, "printed private text")
        return result.stdout

    unknowns = invoke("requests", "--cache", isolated=True, expected=1)
    require(unknowns.count(b"required\thyperfine\t-") == 2 and unknowns.count(b"\tunknown\t") == 2, unknowns)
    invoke("profile", archive, "--nixpkgs", isolated=True, expected=1)
    require(not unknown.exists() and not archive.exists(), "issued a key or left a partial file")
    known = invoke("requests", "--cache")
    require(known.count(b"required\thyperfine\t2.0.0\t") == 2, known)
    invoke("profile", archive, "--nixpkgs")
    markers = (PRIVATE.encode(), SERVICE.encode(), os.fsencode(root) + b"/", os.fsencode(work))
    with zipfile.ZipFile(archive) as bundle:
        for record in bundle.infolist():
            data = bundle.read(record)
            require(all(marker not in data for marker in markers), f"private input in {record.filename}")
    return archive


def activate(check):
    discover(check, "x86_64")
    missing(check)
    worker = services(check)
    check("! command -v hyperfine && test ! -e report.log")
    check(f"grep -q {PRIVATE} profile.nith")
    plan = check("nixith plan", timeout=90)
    require(b"+ hyperfine" in plan and b"report" in plan, plan)
    check("nixith apply", timeout=120)
    check('test "$(cat report.log)" = "hyperfine 2.0.0" && nit verify', timeout=120)
    services(check, worker, report=True)
    check("nixith rollback", timeout=120)
    check("! command -v hyperfine")
    services(check, worker)


def exercise(archive, work):
    original = sha(archive)
    store = work / "saved"
    with guest(store, "aarch64", hosted=archive, discovery=True, tcg=True) as check:
        request(check)
    saved = snapshot(store)
    output = rebuild(store, work)
    require(snapshot(store) == saved, "builder rewrote home")
    final = sha(output)
    with guest(store, hosted=output, restore=1) as check:
        activate(check)
    require(snapshot(store) == saved, "unexpected new home")
    require(sha(archive) == original and sha(output) == final, "archive modified")
    print("PASS reverse request, missing local records, private service, native x86-64 apply and rollback")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="request service ") as tmp:
        exercise(opt.archive.absolute(), Path(tmp).resolve())
