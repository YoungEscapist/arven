#!/usr/bin/env python3
"""Check all cache subsets, no-VM planning and safe resume on concurrent changes."""
import argparse
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import itertools
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch
import zipfile

from vm_source_cache import snapshot
from vm_universal import require
import source_console as app
import source_cache as cache
import source_try as trial


def rejected(call):
    try:
        call()
    except (ValueError, OSError):
        return
    raise AssertionError("an invalid cache operation succeeded")


def options():
    base = ["source-lab", "--fill-cache", "staging"]
    for conflict in (
        ["--try", "a"], ["--check"], ["--build-only"], ["--load", "a"], ["--choose", "a.nith"],
        ["--reuse-from", "a"], ["--print-options", "on"], ["--require-build-lock", "a"],
        ["--example", "component"], ["--print-build-lock"], ["--results", "a"], ["--save", "a"],
        ["--save-results", "a"], ["--fill-cache", "b"], ["--cache", "b"],
    ):
        with patch.object(sys, "argv", base + conflict), redirect_stderr(io.StringIO()):
            try:
                app.cli()
            except SystemExit as error:
                require(error.code == 2, conflict)
            else:
                raise AssertionError(conflict)
    print("PASS 15 conflicting modes rejected before reading the archive")


def exercise(source, fixtures, work):
    rows, _, locks = app.validate(source)
    selections = tuple(trial.NAMES)
    require(set(selections) == set(cache.ORDER) and len(selections) == len(cache.ORDER), "incomplete order")
    for system in app.SYSTEMS:
        for index, subset in enumerate(itertools.product((False, True), repeat=4)):
            folder = work / (system + str(index))
            folder.mkdir(mode=0o700)
            known = set()
            for selection, present in zip(selections, subset, strict=True):
                if present:
                    name = trial.NAMES[selection]
                    shutil.copytree(fixtures / system / name, folder / f"{system}-{name}")
                    known.update(app.results.NODES[selection])
            with ExitStack() as stack:
                current = cache.Cache(stack, folder, rows, locks)
                before = snapshot(folder)
                jobs = cache.schedule(source, rows, locks, system, current)
                built = [node for _, missing in jobs for node in missing]
                require(len(jobs) == 4 and len(built) == len(set(built))
                        and set(built) == set(app.results.NAMES) - known, (system, subset, built))
                output = io.StringIO()
                with redirect_stdout(output), patch.object(trial.Trial, "build", side_effect=AssertionError):
                    cache.fill(source, rows, locks, system, current, plan=True, tcg=False)
                require(f"{len(built) * 2} disposable build VMs" in output.getvalue(), "wrong plan")
                require(snapshot(folder) == before, "plan changed cache contents")
    print("PASS all 32 platform and cache combinations, each missing NAR scheduled once")

    system = app.X86
    folder = work / "races"
    folder.mkdir(mode=0o700)
    # A publisher can supply all outputs between planning and execution.
    with ExitStack() as stack:
        current = cache.Cache(stack, folder, rows, locks)
        for name in trial.NAMES.values():
            shutil.copytree(fixtures / system / name, folder / f"{system}-{name}")
        before = snapshot(folder)
        with redirect_stdout(io.StringIO()), patch.object(trial.Trial, "build", side_effect=AssertionError):
            cache.fill(source, rows, locks, system, current, plan=False, tcg=False)
        require(before == snapshot(folder), "concurrent publication overwritten")
        # No silent expansion of a zero-VM plan after an entry goes missing.
        (folder / f"{system}-hex").rename(work / "saved")
        before = snapshot(folder)
        with redirect_stdout(io.StringIO()), patch.object(trial.Trial, "build", side_effect=AssertionError):
            rejected(lambda: cache.fill(source, rows, locks, system, current, plan=False, tcg=False))
        require(before == snapshot(folder), "missing entry caused a write")
        (work / "saved").rename(folder / f"{system}-hex")
        current.refresh()
        raw = folder / f"{system}-header" / "xxd-header.nar"
        raw.chmod(0o600)
        raw.write_bytes(b"invalid")
        before = snapshot(folder)
        with redirect_stdout(io.StringIO()), patch.object(trial.Trial, "build", side_effect=AssertionError):
            rejected(lambda: cache.fill(source, rows, locks, system, current, plan=False, tcg=False))
        require(before == snapshot(folder), "corrupt entry changed")
    print("PASS concurrent publication reused, disappearance and corruption rejected before building")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("results", type=Path)
    args = parser.parse_args()
    require(os.getuid() and os.geteuid(), "use an ordinary account")
    options()
    with tempfile.TemporaryDirectory(prefix="fill-inputs-") as work, zipfile.ZipFile(args.archive) as source:
        exercise(source, args.results, Path(work))
