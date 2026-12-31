#!/usr/bin/env python3
"""Verify a private handoff copy, including a forged local checksum list and VM leakage."""
import argparse
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_release as release  # noqa: E402


@contextmanager
def refused(reason):
    try:
        yield
    except ValueError as exc:
        if reason not in str(exc):
            raise AssertionError(f"unexpected refusal: {exc}") from exc
    else:
        raise AssertionError("invalid handoff accepted")


def inspect(folder):
    release.verify(folder)
    for path in folder.rglob("*.md"):
        for link in re.findall(r"\]\(([^ )]+)\)", path.read_text()):
            target = (path.parent / link).resolve(strict=True)
            if not target.is_file() or not target.is_relative_to(folder):
                raise AssertionError(f"broken release link in {path.name}")
    sp.run(["sha256sum", "--strict", "-c", release.SUMS], cwd=folder, check=True,
           stdout=sp.DEVNULL, timeout=30)
    # Use the zipapp only after the independent release check, with no executable
    # search path or emulator available. Keep the handoff itself read-only.
    pyz = folder / "terminal" / release.kit.PROGRAM
    result = sp.run([sys.executable, "-I", pyz, "--check"], cwd=folder, stdin=sp.DEVNULL,
                    env=dict(PATH="", HOME=str(folder.parent), LANG="C.UTF-8"), capture_output=True, timeout=60)
    if result.returncode or b"Linux 7.4.0" not in result.stdout:
        raise AssertionError(f"standalone terminal check failed: {result.stderr[:1024]!r}")
    print("PASS offline checksum verification, guide links and terminal zipapp in an isolated path")


def damage(folder):
    for name in ("personal.nith", "terminal/tty-vms", "diagnostic/disk.nx", "screens/.hidden"):
        path = folder / name
        if name.endswith("/tty-vms"):
            path.mkdir()
        else:
            path.write_bytes(b"private")
        with refused("missing or extra"):
            release.verify(folder)
        if path.is_dir():
            path.rmdir()
        else:
            path.unlink()

    guide = folder / release.GUIDE
    original = guide.read_bytes()
    held = folder.parent / "held"
    guide.rename(held)
    with refused("missing or extra"):
        release.verify(folder)
    guide.symlink_to(held)
    with refused("regular file"):
        release.verify(folder)
    guide.unlink()
    guide.hardlink_to(held)
    with refused("regular file"):
        release.verify(folder)
    held.unlink()
    guide.chmod(0o622)
    with refused("regular file"):
        release.verify(folder)
    guide.chmod(0o600)
    guide.write_bytes(original + b"changed")
    with refused("release files differ"):
        release.verify(folder)
    sums = folder / release.SUMS
    trusted = sums.read_bytes()
    sums.write_bytes(trusted.replace(hashlib.sha256(original).hexdigest().encode(),
                                     hashlib.sha256(guide.read_bytes()).hexdigest().encode()))
    # sha256sum now sees a self-consistent set. The reviewed catalog must still win.
    sp.run(["sha256sum", "--strict", "-c", release.SUMS], cwd=folder, check=True,
           stdout=sp.DEVNULL, timeout=30)
    with refused("checksum list differs"):
        release.verify(folder)
    sums.write_bytes(trusted)
    guide.write_bytes(original)
    print("PASS private files, missing files, extra directories, links, unsafe mode and replaced checksums refused")

    for key, (_, payload, length) in release.KITS.items():
        with (folder / key / payload).open("r+b", buffering=0) as f:
            tail = os.pread(f.fileno(), 1, length - 1)
            os.pwrite(f.fileno(), bytes([tail[0] ^ 1]), length - 1)
            with refused("release files differ"):
                release.verify(folder)
            os.pwrite(f.fileno(), tail, length - 1)
    release.verify(folder)
    print("PASS damaged terminal, installer and diagnostic files rejected, clean copy accepted")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o077)
    release.verify(args.folder)
    with tempfile.TemporaryDirectory(prefix="nx-handoff-", dir="/dev/shm") as temp:
        copy = Path(temp) / "Проверка альфы"
        shutil.copytree(args.folder, copy, copy_function=shutil.copyfile)
        inspect(copy)
        damage(copy)
