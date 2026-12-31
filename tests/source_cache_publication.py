#!/usr/bin/env python3
"""Exercise Source Lab's cache directory transactions with real signed build outputs."""
import argparse
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch
import zipfile

from boot import Serial  # noqa: F401
import source_console as app
from source_cache import Cache, label
from vm_universal import require


def rejected(call):
    try:
        call()
    except (OSError, ValueError):
        return
    raise AssertionError("an unsafe cache transaction was accepted")


def exercise(archive, fixtures, work):
    with zipfile.ZipFile(archive) as source:
        rows, projects, locks = app.validate(source)
    key = app.X86, "component", "on"
    name = label(key)
    original = fixtures / app.X86 / "header"
    files = {f.name: f.read_bytes() for f in original.iterdir()}
    require(files["build.lock"] == locks[key], "fixture lock")
    directory = work / "cache"
    directory.mkdir(mode=0o700)
    with ExitStack() as stack:
        first = Cache(stack, directory, rows, locks)
        second = Cache(stack, directory, rows, locks)
        with first.locked(fcntl.LOCK_SH):
            rejected(lambda: second.store(key, files))
        with first.locked(fcntl.LOCK_EX):
            rejected(lambda: Cache(stack, directory, rows, locks))
        with patch.object(app.personal, "publish", side_effect=OSError("interrupted")):
            rejected(lambda: first.store(key, files))
        require(not list(directory.iterdir()), "failed transaction left files")
        require(first.store(key, files), "first publisher did not win")
        entry = directory / name
        before = {p.name: p.stat() for p in entry.iterdir()}
        require(not second.store(key, files), "second publisher replaced a valid winner")
        require({p.name: p.stat() for p in entry.iterdir()} == before, "winner changed")
        fresh = Cache(stack, directory, rows, locks)
        require(fresh.available(key)["header"] == files["xxd-header.nar"], "wrong header bytes")
        require(set(fresh.available((app.X86, "variant", "on"))) == {"xxd"}, "shared dependency")
        require(not fresh.available((app.arm.TARGET, "component", "on")), "cross-architecture output")
        require(not fresh.available((app.X86, "variant", "off")), "unrelated package")
        rejected(lambda: first.separate(first.fd))
        with app.personal.directory(entry) as fd:
            rejected(lambda: first.separate(fd))

        project = work / "request.nxsrc"
        project.write_bytes(projects[key])
        alias = work / "alias"
        alias.symlink_to(entry)
        for option, parent in (("--save", directory), ("--save-results", entry), ("--save-results", alias)):
            cli = [sys.executable, "-I", archive, "--try", project, "--cache", directory, option, parent / "saved"]
            r = sp.run(cli, cwd=work, env={"HOME": str(work), "PATH": "", "TMPDIR": str(work)},
                       stdin=sp.DEVNULL, capture_output=True, timeout=30)
            require(r.returncode != 0 and not r.stdout and b"outside the cache" in r.stderr
                    and not (parent / "saved").exists(), "cache and explicit output overlap")
        print("PASS directory locks, no failed output, concurrent publishers and disjoint destinations")

        # No stale snapshot may authorize publishing over another user's entry.
        bad = work / "second-link"
        os.link(entry / "build.lock", bad)
        rejected(lambda: second.store(key, files))
        bad.unlink()
        keyfile = entry / "options.nith"
        keyfile.chmod(0o600)
        keyfile.write_bytes(b"corrupt")
        rejected(lambda: first.store(key, files))
        require(keyfile.read_bytes() == b"corrupt", "damaged entry was silently replaced")
        shutil.rmtree(entry)
        directory.chmod(0o755)
        rejected(lambda: first.store(key, files))
        directory.chmod(0o700)
        moved = work / "moved"
        directory.rename(moved)
        directory.mkdir(mode=0o700)
        rejected(lambda: first.store(key, files))
        require(not list(moved.iterdir()) and not list(directory.iterdir()), "renamed cache redirected output")
        print("PASS fresh checks of permissions, hard links, contents and pinned directory")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("results", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="cache-publication-") as directory_name:
        exercise(args.archive.resolve(strict=True), args.results.resolve(strict=True), Path(directory_name))
