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


def reject_foreign_output(root, nit, case, other):
    # The two signed outputs have the same size. Supply the actual foreign bytes
    # under the expected native name to exercise verification, not just lookup.
    directory = root / "foreign"
    (directory / "bin").mkdir(parents=True)
    file = directory / "bin/xxd"
    file.write_bytes(f"#!{other.tool}/bin/sh\nexport PATH={other.tool}/bin\n".encode() + case.body)
    file.chmod(0o555)
    archive = source.dump(directory)
    assert source.field(archive) == other.expected and len(archive) == case.target.size
    inputs = root / "swapped"
    inputs.mkdir()
    (inputs / (case.target.expected[7:] + ".nar")).write_bytes(archive)
    command = source.cli(nit, root / "meta", inputs, case.target.system)
    result = sp.run([*command, "--verify-output"], capture_output=True, timeout=5)
    assert result.returncode == 2 and not result.stdout
    assert b"output NAR hash or size mismatch" in result.stderr


def exercise(root, args):
    nit = args.nit
    case, plan = lab.prepare_target(root, args)
    meta, inputs = root / "meta", root / "inputs"
    cmd = source.cli(nit, meta, inputs, case.target.system)
    assert case.out.encode() in plan
    other = source.HOST if case.target == source.ARM else source.ARM
    reject_foreign_output(root, nit, case, other)
    for flags in (("--system",), ("--build-system",), ("--system", "--build-system")):
        wrong = list(cmd)
        for flag in flags:
            wrong[wrong.index(flag) + 1] = other.system
        result = sp.run(wrong, capture_output=True, timeout=5)
        assert result.returncode == 2 and not result.stdout
    # Validly signed metadata for the other machine must not be interchangeable.
    foreign = source.cli(nit, other.fixture, inputs, other.system)
    result = sp.check_output(foreign, timeout=5)
    assert b"missing-cache" in result and result != plan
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
    print(f"PASS {case.target.system}, cross-target rejection, signed inputs, missing and corrupt files, links, incomplete guest replies and export refusal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--nit", type=Path, default=lab.image.nit_cli)
    lab.target_options(parser)
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as an ordinary user")
    with tempfile.TemporaryDirectory() as work:
        exercise(Path(work), options)
