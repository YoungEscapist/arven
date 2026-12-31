#!/usr/bin/env python3
"""Carry a package request from a Linux 7.4.0 user VM into a rebuilt ARM64 session."""
import argparse
import os
from pathlib import Path
import re
import subprocess as sp
import tempfile
from time import monotonic
import zipfile

from vm_home import guest, require, root, snapshot
from vm_profile_tools import sha
from vm_user_packages import POOL, lines, services


MARKER = "personal-nith-request-7b6e2ca4"
EXTRA = ("file", "which")


def discover(check, arch):
    check('test "$(cat /proc/1/comm)" = ninit && test "$(id -un)" = demo')
    for command in ("commands", "nixith --help"):
        guide = check(command)
        require(all(name in guide for name in (b"nixith request NAME", b"nixith requests", b"nixith forget")), guide)
    rows = lines(check, "nit discover --exact which file")
    require(rows == [f"{name}\t{arch}-linux\tcandidate" for name in reversed(EXTRA)], rows)
    for name in EXTRA:
        rows = lines(check, f"nit discover --limit 1 {name}")
        require(rows == [f"{name}\t{arch}-linux\tcandidate"], rows)


def selection(check, pool, *, active=False):
    installed = sorted(["hello", "ripgrep", *EXTRA] if active else ["hello", "ripgrep"])
    available = lines(check, "nit available")
    require(available == [name + ("\tinstalled" if name in installed else "\tavailable")
                          for name in sorted(pool)], available)
    current = lines(check, "nit list")
    require([row.split("\t")[0] for row in current] == installed, current)
    check("nit verify", timeout=180)
    check("test ! -e /profile/bin/file && test ! -e /profile/bin/which")
    if not active:
        check("! command -v file && ! command -v which")


def declaration(check, *, requested):
    output = check("cat profile.nith")
    found = re.findall(rb'^packages "catalog.lock" "native" \[([^\]]+)\]', output, re.M)
    require(len(found) == 1 and MARKER.encode() in output, output)
    names = sorted(name.strip() for name in found[0].decode().split(","))
    require(names == sorted(["hello", "ripgrep", *EXTRA] if requested else ["hello", "ripgrep"]), names)
    return lines(check, "busybox sha256sum profile.nith")


def missing(check, *names):
    rows = lines(check, "nixith requests")
    expected = "Missing from this image: " + ", ".join(names) if names else "No missing package names."
    require(rows and rows[0] == expected, rows)
    if names:
        require("home save" in rows[-1], rows)


def request(check):
    discover(check, "x86_64")
    missing(check)
    worker = services(check)
    selection(check, POOL)
    check(f"echo '# {MARKER}' >>profile.nith && echo {MARKER} >note")
    check("busybox cp profile.nith /tmp/original")
    # 'file-ren' is a prefix of file-rename. A search hit must not be enough.
    for action in ("add file", "request file-ren", "request File", "request busybox", "request file jq",
                   "forget fd", "request file nixithNoSuchCandidate73041",
                   "request file file", "request ../file", "forget hello", "forget ripgrep", "forget file"):
        check(f"! nixith {action}", timeout=90)
        check("busybox cmp /tmp/original profile.nith")
    check("nixith request which file", timeout=90)
    missing(check, *EXTRA)
    check("nixith add jq && nixith remove jq", timeout=90)
    pending = declaration(check, requested=True)
    check("! nixith remove hello")
    check("! nixith add nixithNoSuchCandidate73041")
    check("! nixith remove which")
    check("! nixith plan", timeout=90)
    check("! nixith apply", timeout=90)
    check("! nixith forget file nonexistent73041")
    require(declaration(check, requested=True) == pending, "failed action changed the draft")
    selection(check, POOL)
    services(check, worker)
    check("nixith forget file")
    missing(check, "which")
    check("nixith forget which")
    missing(check)
    declaration(check, requested=False)
    check("nixith plan", timeout=90)
    check("nixith request file which", timeout=90)
    requested = declaration(check, requested=True)
    selection(check, POOL)
    services(check, worker)
    check("home save")
    return requested


def rebuild(work, store):
    output = work / "extended profile.pyz"
    env = dict(os.environ, HOME=str(work), TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")
    table = sp.run([root / "nixith-vm", "requests", "--home", store, "--no-nix", "--cache"],
                   capture_output=True, check=True, cwd=work, stdin=sp.DEVNULL, env=env, timeout=90)
    require(b"--restore 1" in table.stderr and MARKER.encode() not in table.stdout + table.stderr, table.stderr)
    rows = [line.split(b"\t") for line in table.stdout.splitlines()[1:]]
    require(len(rows) == 2 * len((*POOL, *EXTRA)), rows)
    for name in (*POOL, *EXTRA):
        entries = [r for r in rows if r[1] == name.encode()]
        require([r[3] for r in entries] == [b"x86_64-linux", b"aarch64-linux"], entries)
        role = b"optional" if name in ("fd", "jq", "tree") else b"required"
        require(all(r[0] == role and r[4:6] == [b"signed", b"verified"] and int(r[7]) > 0 for r in entries), entries)
    sp.run([root / "nixith-vm", "profile", output, "--home", store, "--restore", "1", "--no-nix", "--nixpkgs"],
           check=True, cwd=work, stdin=sp.DEVNULL, env=env, timeout=300)
    # The host may use package names, but never embed private notes or the source.
    marker = MARKER.encode()
    with zipfile.ZipFile(output) as archive:
        for record in archive.infolist():
            with archive.open(record) as source:
                tail = b""
                while chunk := source.read(1 << 20):
                    data = tail + chunk
                    require(marker not in data, f"private home data reached {record.filename}")
                    tail = data[-len(marker):]
    return output


def activate(check, requested):
    discover(check, "aarch64")
    missing(check)
    check(f'test "$(cat note)" = {MARKER}')
    require(declaration(check, requested=True) == requested, "restored a different draft")
    worker = services(check)
    pool = (*POOL, *EXTRA)
    selection(check, pool)
    plan = check("nixith plan", timeout=180)
    require(b"+ file" in plan and b"+ which" in plan, plan)
    check("! command -v file && ! command -v which")
    check("nixith apply", timeout=180)
    services(check, worker)
    selection(check, pool, active=True)
    check('test "$(which file)" = /run/user/1000/nit/profile/bin/file')
    info = check("file -Lb /profile/bin/rg")
    require(b"ELF 64-bit" in info and b"ARM aarch64" in info, info)
    check("nixith rollback", timeout=180)
    selection(check, pool)
    services(check, worker)
    require(declaration(check, requested=True) == requested, "rollback rewrote the draft")


def exercise(archive, work):
    original = sha(archive)
    store = work / "home"
    start = monotonic()
    with guest(store, hosted=archive, discovery=True) as check:
        print(f"x86-64 ready and home checks: {monotonic() - start:.3f}s", flush=True)
        requested = request(check)
        require(not store.exists(), "stored data before clean shutdown")
    saved = snapshot(store)
    start = monotonic()
    output = rebuild(work, store)
    print(f"Host inspection, packing and privacy scan: {monotonic() - start:.3f}s", flush=True)
    require(snapshot(store) == saved, "builder changed the home store")
    built = sha(output)
    start = monotonic()
    with guest(store, "aarch64", hosted=output, tcg=True, restore=1) as check:
        print(f"ARM64 ready and home checks: {monotonic() - start:.3f}s", flush=True)
        activate(check, requested)
    require(snapshot(store) == saved, "unexpected new home generation")
    require(sha(archive) == original and sha(output) == built, "archive modified")
    print("PASS offline request, cancellation, rebuild from home, explicit native ARM64 apply and rollback")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    if not opt.archive.is_file():
        parser.error("expected a personal archive with the Nixpkgs names snapshot")
    with tempfile.TemporaryDirectory(prefix="user request ") as tmp:
        exercise(opt.archive.absolute(), Path(tmp).resolve())
