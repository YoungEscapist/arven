#!/usr/bin/env python3
"""Check both optional home and ephemeral modes of the user .pyz, without build tools."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

from vm_home import guest, require, snapshot
from vm_user import exercise as ephemeral


def checksum(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def exercise(archive, work):
    store = work / "дом demo"
    tools = work / "tools"
    tools.mkdir()
    if dirname := shutil.which("dirname"):
        (tools / "dirname").symlink_to(Path(dirname).absolute())
    cwd = work / "empty"
    cwd.mkdir()

    def cli(*args, expected=0):
        result = sp.run([sys.executable, "-I", archive, "--home", store, *args], cwd=cwd,
                        env=dict(HOME=str(cwd), TMPDIR=str(cwd), PATH=str(cwd)),
                        stdout=sp.PIPE, stderr=sp.STDOUT, stdin=sp.DEVNULL, timeout=30)
        require(result.returncode == expected and b"Traceback" not in result.stdout, result.stdout)
        require(not any(cwd.iterdir()), "CLI left unexpected files behind")
        return result.stdout

    before = checksum(archive)
    require(b"No saved" in cli("--history"), "missing empty history")
    cli("--history", "--restore", "1", expected=2)
    cli("--check", "--restore", "0", expected=2)
    cli("--check", "--restore", "1", expected=1)
    require(not store.exists(), "selection or history created a store")
    with guest(store, archive=archive) as check:
        check("svc apply demo")
        check("echo hello >note")
        check("home save")
        check("echo late >note")
    first = snapshot(store)
    require(b"\tOK" in cli("--history"), "saved home failed validation")
    require(cli("--check").count(b" + home") == 2, "both CPU images must support the saved home")

    with guest(store, "aarch64", archive=archive) as check:
        check('test "$(cat note)" = hello && test "$(cat greeting.log)" = "Hello, world!"')
        require(b"greeting" not in check("svc list"), "automatically activated saved service")
        check("echo arm >note")
        check("home save")
    second = snapshot(store)
    require(first.items() < second.items(), "ARM did not append")
    with guest(store, archive=archive, tcg=True, restore=1) as check:
        check('test "$(cat note)" = hello')
        check("home save")
        check("home cancel")
    require(snapshot(store) == second, "cancel rewrote history")
    with guest(store, archive=archive, interrupt=True) as check:
        check('test "$(cat note)" = arm')
        check("home save")
    require(snapshot(store) == second, "QEMU interruption rewrote history")
    require(before == checksum(archive), "archive modified")
    print("PASS standalone --home, --check, --history, --restore, x86-64 KVM/TCG, ARM64 TCG, clean empty directory")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    archive = args.archive.absolute()
    with tempfile.TemporaryDirectory(prefix="nixith home demo ") as tmp:
        work = Path(tmp).resolve()
        exercise(archive, work)
        for target in ("x86_64-linux", "aarch64-linux"):
            empty = work / target / "empty"
            empty.mkdir(parents=True)
            ephemeral(archive, empty, False, target, True)
