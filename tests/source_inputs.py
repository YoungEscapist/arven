#!/usr/bin/env python3
"""Reject incomplete or substituted xxd-include inputs and partial export attempts."""
import argparse
from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import subprocess as sp
import tempfile

import source_case as source
import vm_source_build as lab


def reject(fn, *args):
    try:
        fn(*args)
    except (ValueError, OSError):
        return
    raise AssertionError(f"unexpected success: {fn.__name__}")


def exercise(root, nit):
    case, plan = lab.prepare(root, nit)
    meta, inputs = root / "meta", root / "inputs"
    cmd = source.cli(nit, meta, inputs)
    assert case.out.encode() in plan
    for name in ("recipe.sig", "index.sig", "recipe.tsv", "index.tsv", "recipe.pub", "index.pub"):
        path = meta / name
        data = path.read_bytes()
        path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        result = sp.run(cmd, capture_output=True, timeout=5)
        assert result.returncode == 2 and not result.stdout
        path.write_bytes(data)
    for path in sorted(inputs.iterdir()):
        saved = root / "held"
        path.rename(saved)
        incomplete = sp.check_output(cmd, timeout=5)
        assert b"missing" in incomplete and incomplete != plan
        path.symlink_to(saved)
        result = sp.run(cmd, capture_output=True, timeout=5)
        assert result.returncode == 2 and not result.stdout
        path.unlink()
        data = saved.read_bytes()
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        result = sp.run(cmd, capture_output=True, timeout=5)
        assert result.returncode == 2 and not result.stdout
        saved.replace(path)
    assert sp.check_output(cmd, timeout=5) == plan
    with redirect_stderr(io.StringIO()):
        reject(lab.payload, b"NIT-SOURCE complete\nNIXITH-SHUTDOWN\n")
        reject(lab.payload, b"NIT-SOURCE nar 00\nNIT-SOURCE complete\nNIXITH-SHUTDOWN\n")
    target = root / "not-created.nar"
    reject(lab.export, target, b"A", b"B")
    reject(lab.export, target, b"A", b"A")
    assert not target.exists()
    # /dev/shm is deliberately not a public export destination.
    reject(lab.destination, Path("/dev/null"))
    target.write_bytes(b"untouched")
    reject(lab.destination, target)
    assert target.read_bytes() == b"untouched"
    print("PASS signed inputs, missing and corrupt files, links, incomplete guest replies and export refusal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--nit", type=Path, default=lab.image.nit_cli)
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as an ordinary user")
    with tempfile.TemporaryDirectory() as work:
        exercise(Path(work), options.nit)
