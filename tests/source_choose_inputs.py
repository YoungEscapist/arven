#!/usr/bin/env python3
"""Check the menu's plans, cache isolation, CLI and output identity without QEMU."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch
import zipfile

from boot import Serial  # noqa: F401
import source_choose
import source_console as app
from source_build_common import require


def rejected(function, *args):
    try:
        function(*args)
    except (OSError, ValueError):
        return
    raise AssertionError("an invalid selection or destination was accepted")


def check_cli(program, root):
    env = {"HOME": str(root), "TMPDIR": str(root), "PATH": str(root), "LC_ALL": "C"}
    for extra in ([], ["--check"], ["--try", "request"], ["--example", "component"],
                  ["--plan"], ["--tcg"], ["--load", "file"], ["--save", "saved"],
                  ["--results", "results"], ["--reuse-from", "cache"], ["--save-results", "new"],
                  ["--print-options", "on"], ["--require-build-lock", "a"], ["--print-build-lock"],
                  ["--choose", "b.nith"], ["--system", "x86_64-linux", "--system", "aarch64-linux"]):
        result = sp.run([sys.executable, "-I", program, "--choose", "a.nith", *extra], cwd=root,
                        env=env, input=b"1\r\r", capture_output=True, timeout=15)
        require(result.returncode == (2 if extra else 1) and not result.stdout
                and result.stderr and b"Traceback" not in result.stderr, ("unexpected CLI outcome", extra))
        require(not list(root.iterdir()), "a refused command modified the workspace")
        if not extra:
            require(b"interactive terminal" in result.stderr, "stdin redirection accepted")
    for filename in ("request", ".nith", "file.nxsrc", "-", "file.NITH"):
        result = sp.run([sys.executable, "-I", program, "--choose", filename], cwd=root,
                        env=env, input=b"", capture_output=True, timeout=15)
        require(result.returncode == 2 and b".nith filename" in result.stderr
                and not list(root.iterdir()), "expected a new Nith project filename")
    print("PASS terminal required, 15 option conflicts and 5 invalid names")


def check_plans(archive, rows, locks, root):
    cache = root / "cache"
    cache.mkdir(mode=0o700)
    nodes = {system: set() for system in app.SYSTEMS}
    count = 0

    def add(system, example, choice):
        key = system, example, choice
        target = cache / app.source_cache.label(key)
        target.mkdir(mode=0o700)
        (target / "build.lock").write_bytes(locks[key])
        for name in app.results.CONTROLS:
            (target / name).write_bytes(archive.read(f"{system}/{example}/{choice}.{name}"))
        for node in app.results.NODES[example, choice]:
            nodes[system].add(node)
            data = archive.read(app.results.package(system, node))
            (target / app.results.NAMES[node]).write_bytes(data)

    def verify():
        nonlocal count
        with ExitStack() as stack:
            snapshot = app.source_cache.Cache(stack, cache, rows, locks)
            for system in app.SYSTEMS:
                menu = tuple(app.choices(archive, rows, locks, system, snapshot))
                source_choose.check_choices(system, menu)
                for example, choice, guests, steps in menu:
                    outputs = app.results.NODES[example, choice]
                    expected = tuple((app.results.NAMES[n], n in nodes[system]) for n in outputs)
                    require(steps == expected and guests == 2 * len(set(outputs) - nodes[system]),
                            "menu disagrees with the verified cache")
                    count += 1

    verify()
    for system in app.SYSTEMS:
        for example, choice in (("component", "on"), ("variant", "on"), ("variant", "off")):
            add(system, example, choice)
            verify()
    print("PASS", count, "empty, shared, mixed-architecture and full-cache menu entries")
    with ExitStack() as stack:
        snapshot = app.source_cache.Cache(stack, cache, rows, locks)
        args = archive, rows, locks, app.X86, snapshot
        with patch.object(source_choose, "select", side_effect=AssertionError("menu opened inside cache")):
            rejected(app.choose_file, *args, cache / "invalid.nith")
            rejected(app.choose_file, *args, next(cache.iterdir()) / "invalid.nith")
        target = root / "target"
        target.mkdir()
        (root / "alias").symlink_to(target, target_is_directory=True)
        with patch.object(source_choose, "select", return_value=("variant", "other")):
            rejected(app.choose_file, *args, target / "choice.nith")
            rejected(app.choose_file, *args, root / "alias" / "choice.nith")

        def move_parent(*_):
            target.rename(root / "old")
            target.mkdir()
            return "variant", "off"

        with patch.object(source_choose, "select", side_effect=move_parent):
            rejected(app.choose_file, *args, target / "choice.nith")
        require(not list(target.iterdir()) and not list((root / "old").iterdir()), "wrote into replaced parent")
    entry = next(cache.iterdir())
    (entry / "outputs.tsv").write_bytes(b"invalid")
    with ExitStack() as stack:
        rejected(app.source_cache.Cache, stack, cache, rows, locks)
    print("PASS no cache writes, corrupt entry, invalid selection, symlink and replaced parent refused")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary test account")
    program = args.archive.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="choose-input-") as directory, zipfile.ZipFile(program) as archive:
        root = Path(directory)
        check_cli(program, root)
        rows, _, locks = app.validate(archive)
        check_plans(archive, rows, locks, root)
