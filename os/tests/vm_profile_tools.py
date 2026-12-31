#!/usr/bin/env python3
"""Move a personal file + which profile from x86-64 to ARM64 using the host archive reader."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

from vm_home import guest, require, root, snapshot


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def exercise(archive, work):
    before = sha(archive)
    store = work / "versions"
    draft = work / "private.nith"
    draft.write_bytes(b"# private draft\r\n" + (root / "configs/user/profile.nith").read_bytes())
    draft.chmod(0o600)
    original = sha(draft)
    exported = work / "export.nith"
    for arch, native in (("x86_64", b"x86-64"), ("aarch64", b"ARM aarch64")):
        first = arch == "x86_64"
        with guest(store, arch, hosted=archive, config=draft if first else None) as check:
            require((original if first else sha(exported)).encode() in check("busybox sha256sum profile.nith"),
                    "restored a different draft")
            check("! command -v file && ! command -v which")
            if first:
                check("nixith add file which")
            plan = check("nixith plan", timeout=120)
            require(b"+ file" in plan and b"+ which" in plan, plan)
            check("nixith apply", timeout=150)
            check("nit verify", timeout=150)
            check('test "$(which file)" = /run/user/1000/nit/profile/bin/file')
            info = check("file -Lb /profile/bin/rg")
            require(b"ELF 64-bit" in info and native in info, info)
            check("nixith rollback", timeout=150)
            check("! command -v file && ! command -v which")
            if first:
                check("home save")
        require(sha(archive) == before and sha(draft) == original, "archive or source changed")
        if first:
            saved = snapshot(store)
            sp.run([sys.executable, root / "preview", "user", "--home", store, "--save-config", exported],
                   stdin=sp.DEVNULL, check=True, timeout=15)
            require(b"# private draft\r\n" in exported.read_bytes(), "lost comments")
        else:
            require(saved == snapshot(store), "unexpected second generation")
    print("PASS preview user --archive with file and which, native ELF, explicit activation, save and rollback")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="user tools ") as tmp:
        exercise(opt.archive.absolute(), Path(tmp).resolve())
