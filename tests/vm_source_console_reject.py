#!/usr/bin/env python3
"""Damage only the delivered NAR inside a test initrd. The guest must not open a session."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch
import zipfile

from boot import Serial
from source_builder_inputs import require, flipped
import source_console as app


def challenge(archive, rows, locks, directory, tcg, dependency):
    key, supplied = app.results.read(directory, rows, locks)
    platform, kind, choice = key
    node = "xxd" if dependency else next(reversed(supplied))
    require(node in supplied, "missing dependency")
    filename = app.results.paths(locks[key], kind, choice)[node][0]
    overlay = app.results.overlay

    def damage(stream, files):
        require(files[filename] == supplied[node], "not the supplied output")
        overlay(stream, {**files, filename: flipped(files[filename])})

    with ExitStack() as stack, tempfile.TemporaryDirectory(prefix="lab-reject-") as work:
        with patch.object(app.results, "overlay", damage):
            fds, kernel, initrd = app.load(archive, rows, stack, platform, kind, supplied)
        cmd = app.command(platform, kernel, initrd, tcg, False, choice, True)
        proc = sp.Popen(cmd, cwd=work, pass_fds=fds, stdin=sp.DEVNULL, stdout=sp.PIPE,
                        stderr=sp.STDOUT, start_new_session=True)
        serial = Serial(proc)
        try:
            log = serial.wait(b"ninit: seed-image failed", 90)
            require(b"nit: " in log and b"output NAR hash or size mismatch" in log
                    and b"Source Lab  /  Verified store" not in log and b"NIXITH-SOURCE ready" not in log,
                    log[-700:])
        finally:
            # There is no session to request shutdown if its prerequisite failed.
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=5)
                except sp.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=5)
        print("PASS", platform, kind, node, "guest nit refused changed NAR before binding the store", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("archive", type=Path)
    cli.add_argument("results", type=Path, nargs="+")
    cli.add_argument("--tcg", action="store_true")
    cli.add_argument("--dependency", action="store_true")
    args = cli.parse_args()
    if not os.getuid() or not os.geteuid():
        cli.error("run as a normal user")
    os.environ.setdefault("QEMU_AARCH64", app.arm.local_qemu(Path(__file__).resolve().parents[1]))
    try:
        with zipfile.ZipFile(args.archive) as source:
            rows, _, locks = app.validate(source)
            for path in args.results:
                challenge(source, rows, locks, path, args.tcg, args.dependency)
    except (ValueError, RuntimeError, OSError, sp.SubprocessError, zipfile.BadZipFile) as exc:
        sys.exit(f"vm-source-console-reject: {exc}")
