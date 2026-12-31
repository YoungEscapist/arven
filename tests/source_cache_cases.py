#!/usr/bin/env python3
"""Check Source Lab cache validation and reuse plans without host build tools."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile
import zipfile

from boot import Serial  # noqa: F401
import source_console as app
from vm_universal import require

PRIVATE = b"private-example-2511"


def snapshot(work):
    # Include directory timestamps to catch transient files, and never open FIFOs.
    return {path: (stat.st_ino, stat.st_mode, stat.st_size, stat.st_ctime_ns)
            for path in [work, *work.rglob("*")]
            for stat in [path.lstat()]}


def exercise(archive, fixtures, work):
    empty_bin = work / "bin"
    empty_bin.mkdir()
    env = {"HOME": str(work), "TMPDIR": str(work), "PATH": str(empty_bin), "LC_ALL": "C"}
    cache = work / "cache"
    cache.mkdir(mode=0o700)
    with zipfile.ZipFile(archive) as source:
        _, choices, _ = app.validate(source)
    projects = {}
    for (system, kind, flag), data in choices.items():
        name = app.trial.NAMES[kind, flag]
        path = work / f"{system}-{name}.nxsrc"
        path.write_bytes(data)
        projects[system, name] = path, app.results.NODES[kind, flag]

    def cli(*args, fail=False):
        before = snapshot(work)
        run = sp.run([sys.executable, "-I", archive, *args], env=env, cwd=work,
                     stdin=sp.DEVNULL, capture_output=True, timeout=30)
        require(before == snapshot(work), (args, "modified workspace"))
        output = run.stdout + run.stderr
        require(PRIVATE not in output and b"Traceback" not in output, "data leak or traceback")
        if fail:
            require(run.returncode > 0 and not run.stdout and run.stderr, (args, run.returncode))
        else:
            require(run.returncode == 0 and not run.stderr, (args, run.returncode))
        return run.stdout

    def add(system, name):
        return shutil.copytree(fixtures / system / name, cache / f"{system}-{name}")

    def plans():
        cli("--check", "--cache", cache)
        for (system, name), (path, nodes) in projects.items():
            output = cli("--try", path, "--cache", cache, "--plan")
            expected = []
            for node in nodes:
                filename = app.results.NAMES[node]
                if any((entry / filename).exists() for entry in cache.glob(system + "-*")):
                    expected.append(filename.encode())
            reused = [line.split()[1] for line in output.splitlines() if line.startswith(b"reuse ")]
            count = 2 * (len(nodes) - len(expected))
            require(sorted(reused) == sorted(expected)
                    and re.findall(rb"(\d+) disposable build VMs", output) == [str(count).encode()],
                    (system, name, "wrong reuse or VM count"))

    plans()
    header = add(app.X86, "header")
    plans()
    add(app.arm.TARGET, "array")
    plans()
    for system, name in projects:
        if not (cache / f"{system}-{name}").exists():
            add(system, name)
    plans()
    print("PASS empty, partial, mixed-architecture and complete cache plans")

    project = projects[app.X86, "array"][0]
    plan = ("--try", project, "--plan")
    check = ("--check", "--cache", cache)
    for args in (("--cache", cache), (*check, "--cache", cache),
                 (*check, "--results", header), ("--load", project, "--cache", cache)):
        cli(*args, fail=True)

    def reject(root=cache):
        cli("--check", "--cache", root, fail=True)
        cli(*plan, "--cache", root, fail=True)

    for mode in (0o750, 0o701):
        cache.chmod(mode)
        reject()
    cache.chmod(0o700)
    link = work / "link"
    link.symlink_to(cache)
    reject(link)
    unknown = cache / PRIVATE.decode()
    unknown.mkdir()
    reject()
    unknown.rmdir()
    os.mkfifo(unknown)
    reject()
    unknown.unlink()

    saved = work / "saved"
    header.rename(saved)
    header.symlink_to(saved)
    reject()
    header.unlink()
    # Both directories verify individually, but their cache keys are swapped.
    array = cache / f"{app.X86}-array"
    array.rename(header)
    saved.rename(array)
    reject()
    array.rename(saved)
    header.rename(array)
    saved.rename(header)

    nar = header / "xxd-include.nar"
    nar.rename(saved)
    nar.symlink_to(saved)
    reject()
    nar.unlink()
    os.mkfifo(nar)
    reject()
    nar.unlink()
    raw = saved.read_bytes()
    nar.write_bytes(PRIVATE + raw[len(PRIVATE):])
    reject()
    print("PASS conflicting flags, permissions, unknown and swapped entries, links, pipes and corruption")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("fixtures", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="cache-cases-", dir="/dev/shm") as directory:
        exercise(args.archive.resolve(strict=True), args.fixtures.resolve(strict=True), Path(directory))
