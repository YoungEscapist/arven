#!/usr/bin/env python3
"""Move a personal Nith draft between diskless 7.4.0 VMs without carrying active state."""
import os
from pathlib import Path
import re
import sys
import tempfile

from vm_home import guest, require, snapshot
from vm_user import unprivileged


POOL = ("fd", "hello", "jq", "ripgrep", "tree")
REPORT = ('service report { type = oneshot exec = ["pkg:jq/jq", "-n", "6 * 7"] '
          'log = "/home/demo/report.log" }')


def lines(check, command):
    # These commands fit on one serial line. Remove the echoed command and status.
    output = check(command, timeout=180)
    return output.partition(b"\n")[2].partition(b"__RESULT_0\n")[0].decode().splitlines()


def selection(check, *, jq):
    installed = ["hello", "jq", "ripgrep"] if jq else ["hello", "ripgrep"]
    expected = [name + ("\tinstalled" if name in installed else "\tavailable") for name in POOL]
    actual = lines(check, "nit available")
    require(actual == expected, actual)
    names = [row.split("\t")[0] for row in lines(check, "nit list")]
    require(names == installed, names)
    check("nit verify", timeout=180)
    check('test "$(hello)" = "Hello, world!" && rg -q "^ID=nixith$" /etc/os-release')
    if jq:
        check('test -x "$personal/bin/jq" && test "$(jq -n "6 * 7")" = 42')
        check('! busybox cmp -s "$personal/nit.lock" /tmp/base.lock')
    else:
        check('! command -v jq && test ! -e "$personal/bin/jq"')
        check('busybox cmp "$personal/nit.lock" /tmp/base.lock')
    check("busybox cmp /profile/nit.lock /tmp/system.lock && test ! -e /profile/bin/jq")


def services(check, worker=None, *, report=False):
    output = check("svc snapshot")
    require(b"\tuser@demo:" in output, output)
    rows = re.findall(rb"^(\w+)\t(\w+)\t(\d+)\t", output, re.M)
    jobs = {name: int(pid) for name, state, pid in rows if state == b"up"}
    expected = {b"worker", b"boot", b"report"} if report else {b"worker", b"boot"}
    require(set(jobs) == expected and len(rows) == len(expected), output)
    pid = jobs[b"worker"]
    require(pid > 1 and (worker is None or pid == worker), (worker, output))
    return pid


def initial(check, arch):
    unprivileged(check("cat /proc/$$/status"))
    check('test "$(nixith source)" = /home/demo/profile.nith && test -w profile.nith')
    check('personal=/run/user/1000/nit/profile && test -r "$personal/nit.lock"')
    check(f'test "$(busybox head -n1 "$personal/nit.lock" | busybox cut -f4)" = {arch}-linux')
    check('busybox cp /profile/nit.lock /tmp/system.lock && busybox cp "$personal/nit.lock" /tmp/base.lock')
    for directory in ("/nix/store", "/etc/nit"):
        check(f"test -d {directory} && test ! -w {directory} && ! busybox touch {directory}/denied")
    check("test ! -w /run/ninitctl && test ! -w /profile/nit.lock && test ! -e report.log")
    worker = services(check)
    unprivileged(check(f"cat /proc/{worker}/status"))
    check("! nit install jq", timeout=180)
    check("! svc apply", timeout=90)
    selection(check, jq=False)
    services(check, worker)
    return worker


def plan(check, *changes):
    check('busybox cp "$personal/nit.lock" /tmp/current.lock && svc snapshot >/tmp/services')
    check('busybox readlink -f "$personal" >/tmp/selected && busybox cp profile.nith /tmp/draft')
    reply = check("nixith plan" if changes else "! nixith plan", timeout=180)
    for change in changes:
        require(change in reply, reply)
    check('busybox readlink -f "$personal" | busybox cmp /tmp/selected -')
    check('busybox cmp "$personal/nit.lock" /tmp/current.lock && busybox cmp profile.nith /tmp/draft')
    check("svc snapshot | busybox cmp /tmp/services -")
    check("busybox cmp /profile/nit.lock /tmp/system.lock")


def applied(check, worker):
    check("nixith apply", timeout=180)
    services(check, worker, report=True)
    selection(check, jq=True)
    check('test "$(cat report.log)" = 42 && test "$(busybox stat -c %u report.log)" = 1000')


def exercise(store):
    with guest(store, packages=True) as check:
        worker = initial(check, "x86_64")
        check("busybox grep -Fq 'packages \"catalog.lock\" \"native\"' profile.nith")
        check("nixith add jq", timeout=180)
        plan(check, b"+ jq")
        selection(check, jq=False)
        services(check, worker)
        check("nixith apply", timeout=180)
        selection(check, jq=True)
        services(check, worker)

        check("busybox sed -i 's/requires = \\[worker\\]/requires = [worker, report]/' profile.nith")
        check(f"echo '{REPORT}' >>profile.nith")
        plan(check, b"start report")
        check("test ! -e report.log")
        services(check, worker)
        applied(check, worker)
        check("busybox cp profile.nith /tmp/valid")
        check("! nixith remove jq", timeout=180)
        check("busybox cmp profile.nith /tmp/valid")
        check("echo 'service broken {' >>profile.nith")
        plan(check)
        check("! nixith apply", timeout=180)
        services(check, worker, report=True)
        selection(check, jq=True)
        check("busybox cp /tmp/valid profile.nith && busybox rm report.log")
        draft = lines(check, "busybox sha256sum profile.nith")
        check("home save", timeout=90)
        require(not os.path.lexists(store), "draft published before shutdown")
    saved = snapshot(store)
    print("PASS x86-64 private packages and services, stable worker, rejected edits, unchanged system")

    with guest(store, "aarch64", packages=True) as check:
        worker = initial(check, "aarch64")
        require(lines(check, "busybox sha256sum profile.nith") == draft, "draft changed across targets")
        plan(check, b"+ jq", b"start report")
        selection(check, jq=False)
        services(check, worker)
        check("test ! -e report.log")
        applied(check, worker)
        check("nixith rollback", timeout=180)
        selection(check, jq=False)
        services(check, worker)
        require(lines(check, "busybox sha256sum profile.nith") == draft, "rollback rewrote draft")
    require(snapshot(store) == saved, "ARM64 session published an unrequested home generation")
    print("PASS restored ARM64 draft, explicit native activation, report = 42, joint rollback and no save")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith user packages ") as tmp:
        exercise(Path(tmp).resolve() / "store")
