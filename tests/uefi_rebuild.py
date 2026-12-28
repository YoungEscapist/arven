#!/usr/bin/env python3
"""Compare the offline nit build to a disposable rebuild with the same OVMF bytes."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import uefi_runtime as vm  # noqa: E402


def verify(directory):
    with ExitStack() as stack:
        vm.load(directory, stack)
    return (directory / "manifest.json").read_bytes()


def exercise(directory, lab):
    original = verify(directory)
    with tempfile.TemporaryDirectory(prefix="UEFI rebuild ", dir=directory.parent) as tmp:
        work = Path(tmp)
        stage = work / "separate build"
        command = [sys.executable, root / "tools/make_uefi.py", stage, "--lab", lab, "--firmware", directory]
        sp.run(command, cwd=work, stdin=sp.DEVNULL, check=True, timeout=180)
        # Both sets of files have just been independently rehashed by load().
        if verify(stage) != original:
            raise AssertionError("published and independently built UEFI images differ")
        blocked = sp.run(command, cwd=work, stdin=sp.DEVNULL, capture_output=True, timeout=15)
        if (blocked.returncode != 1 or b"new regular output directory" not in blocked.stderr
                or verify(stage) != original or set(work.iterdir()) != {stage}):
            raise AssertionError("existing UEFI output was not preserved")
    if verify(directory) != original:
        raise AssertionError("rebuild changed the published UEFI lab")
    print("PASS identical disk, firmware and manifest from a separate build, existing output protected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--lab", required=True, type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    exercise(args.directory.absolute(), args.lab.absolute())
