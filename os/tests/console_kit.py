#!/usr/bin/env python3
"""Exercise the local alpha handoff and reject personal or altered kit files."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_kit as kit  # noqa: E402


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def refuses(fn, *args):
    try:
        fn(*args)
    except (ValueError, OSError):
        return
    raise AssertionError(f"unexpected success in {fn.__name__}")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def exercise(source, work):
    kit.verify(source)
    program = source / kit.PROGRAM
    original = program.stat()
    contents = json.loads((source / "BUILD.json").read_bytes())
    require(contents["installer"] == kit.PROGRAM and contents["sha256"] == digest(program),
            "mismatched program provenance")
    image = contents["image"]
    require((image["version"], image["system"], image["terminal"]) == ("7.4.0", "x86_64-linux", "ttyS0"),
            "wrong kernel or console")
    archive = work / "Проверка комплекта"
    shutil.copytree(source, archive)
    kit.verify(archive)
    sp.run(["sha256sum", "--check", kit.CHECKSUMS], check=True, cwd=archive, timeout=30)
    for name in (*kit.MEMBERS, kit.CHECKSUMS):
        target = archive / name
        require(stat.S_IMODE(target.stat().st_mode) == 0o400, "kit item unexpectedly writable")
        target.chmod(0o600)
        with target.open("r+b") as output:
            pos = target.stat().st_size // 2
            output.seek(pos)
            initial = output.read(1)
            output.seek(pos)
            output.write(bytes([initial[0] ^ 16]))
            output.flush()
            refuses(kit.verify, archive)
            output.seek(pos)
            output.write(initial)
        target.chmod(0o400)
        moved = work / "original"
        target.rename(moved)
        refuses(kit.verify, archive)
        target.symlink_to(moved)
        refuses(kit.verify, archive)
        target.unlink()
        moved.rename(target)
    kit.verify(archive)
    for name in ("tty-vms", "console-vms"):
        private = archive / name
        private.mkdir(mode=0o700)
        (private / "disk.nx").write_bytes(b"synthetic data")
        refuses(kit.verify, archive)
        shutil.rmtree(private)
    extra = archive / ".secret"
    extra.touch()
    refuses(kit.verify, archive)
    extra.unlink()
    alias = work / "alias"
    alias.symlink_to(archive, target_is_directory=True)
    refuses(kit.verify, alias)
    alias.unlink()
    os.link(archive / kit.PROGRAM, alias)
    refuses(kit.verify, archive)
    alias.unlink()
    archive.chmod(0o777)
    refuses(kit.verify, archive)
    archive.chmod(0o700)
    kit.verify(archive)
    # The publisher refuses a collision even if a concurrent process created
    # a directory between the initial check and the final rename.
    with tempfile.TemporaryDirectory(prefix=".kit-test-", dir=ROOT / "build") as parent:
        dest = Path(parent) / "new"

        def collision(stage, output):
            output.mkdir()
            from personal import publish
            publish(stage, output)

        with patch.object(kit, "publish", side_effect=collision):
            refuses(kit.build, dest, program)
        require(dest.is_dir() and not list(dest.iterdir()), "publisher overwrote an existing directory")
        refuses(kit.build, dest, program)
        require(list(dest.parent.iterdir()) == [dest], "failed publication leaked staging files")
        dest.rmdir()
        bad = work / "bad.pyz"
        with bad.open("wb") as stream:
            stream.truncate(kit.SIZE)
        refuses(kit.build, dest, bad)
        require(not list(dest.parent.iterdir()), "incorrect source was published")
    require(original.st_ctime_ns == program.stat().st_ctime_ns and digest(program) == contents["sha256"],
            "the checks changed the original kit")
    print("PASS provenance, independent checksums, rejected missing, altered and private files, atomic handoff")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="console-kit-", dir="/dev/shm") as temp:
        exercise(args.folder, Path(temp))
