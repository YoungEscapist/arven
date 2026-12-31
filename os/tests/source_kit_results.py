#!/usr/bin/env python3
"""Check an existing pair of Source Kit inputs and results. Never launch QEMU."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from io import StringIO
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch

from source_case import ROOT, require
import source_kit as kit
import source_kit_build as builder


def invoke(*args, ok=False):
    # The check and refusal paths have no need of Nix or QEMU.
    child = sp.run([sys.executable, "-B", ROOT / "source-kit", *args], env=dict(os.environ, PATH=""),
                   stdin=sp.DEVNULL, capture_output=True, timeout=15)
    require(b"Traceback" not in child.stderr, f"unclean failure: {child.stderr[:240]!r}")
    if ok:
        require(child.returncode == 0 and not child.stderr and child.stdout.startswith(b"Verified "),
                f"verification failed: {child.stderr[:240]!r}")
    else:
        require(child.returncode != 0 and not child.stdout and b"Building " not in child.stderr,
                "accepted invalid result or started a guest before validation")


def verify_set(work, source, results, steps, lock):
    invoke("check", source, "--results", results, "--require-build-lock", source / "build.lock", ok=True)
    with kit.personal.directory(results) as fd:
        files = {name: kit.personal.read(fd, name, kit.MAX) for name in os.listdir(fd)}
    require(files["build.lock"] == lock, "result lock differs")
    folder = work / "Новая папка"
    folder.mkdir()
    for name, data in files.items():
        kit.write(folder / name, data)
    key = folder / steps[0].filename
    args = ("check", source, "--results", folder)
    invoke(*args, ok=True)
    for name, data in files.items():
        path = folder / name
        path.unlink()
        invoke(*args)
        kit.write(path, data[:-1] + bytes([data[-1] ^ 1]))
        invoke(*args)
        path.unlink()
        kit.write(path, data)
    invoke(*args, "--output-nar", key)
    invoke(*args, "--header-nar", key)
    invoke(*args, "--results", folder)
    (folder / "extra").touch()
    invoke(*args)
    (folder / "extra").unlink()
    key.unlink()
    key.symlink_to(results.absolute() / key.name)
    invoke(*args)
    key.unlink()
    os.mkfifo(key)
    invoke(*args)
    other = work / "wrong.lock"
    kit.write(other, lock + b"\n")
    output = work / "refused"
    invoke("build", source, output, "--require-build-lock", other)
    invoke("build", source, source / "nested")
    invoke("build", source, results)
    invoke("build", source, key)
    require(not output.exists() and not (source / "nested").exists() and stat.S_ISFIFO(key.lstat().st_mode),
            "invalid build changed its output path")
    link = work / "link"
    link.symlink_to(output)
    invoke("build", source, link)
    require(link.is_symlink() and not output.exists(), "replaced a symbolic link")
    print("PASS exact result list, metadata, lock, tampering, special files, and occupied paths")


def interrupted(work, source, steps, choice, request, files, results):
    # No fake signatures or built outputs. Feed a real verified first result
    # to the loop, then interrupt the second guest before any publication.
    new = next((step for step in steps if step.archive not in files), None)
    if new is None:
        return
    import vm_source_build as guest
    target = work / "no-partial-output"
    data = kit.raw(results / new.filename)
    trial = work / "interruption"
    trial.mkdir()
    with (patch.object(builder, "guest_args", return_value=None),
          patch.object(builder, "prepare", return_value=None),
          patch.object(guest, "launch", side_effect=[b"first", ValueError("interrupted")]) as launch,
          patch.object(builder, "answer", return_value=data),
          redirect_stderr(StringIO())):
        try:
            builder.build(trial, source, choice, request, files, target, False)
        except ValueError as exc:
            require(str(exc) == "interrupted", "unexpected error before second guest")
        else:
            raise ValueError("published an unconfirmed result")
        require(launch.call_count == 2 and not target.exists(), "interrupted publication")
    print("PASS interruption after first authenticated guest leaves no partial result")


def race(work, source, steps, choice, results, lock):
    outputs = {step.node: kit.raw(results / step.filename) for step in steps}
    target = work / "reserved"

    def run(_):
        try:
            builder.publish(target, steps, outputs, choice, lock)
            return True
        except FileExistsError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        require(sum(pool.map(run, range(2))) == 1, "concurrent publication did not have one winner")
    require(stat.S_IMODE(target.stat().st_mode) == 0o700 and
            all(stat.S_IMODE(item.stat().st_mode) == 0o400 for item in target.iterdir()), "unexpected result mode")
    require(not list(work.glob(".nit-results-*")), "incomplete result directory left behind")
    invoke("check", source, "--results", target, ok=True)
    print("PASS one concurrent publisher, private modes and no staging directory")


def run(args):
    with tempfile.TemporaryDirectory(prefix="kit-results-") as directory:
        work = Path(directory)
        source = work / "verified"
        kit.receive(args.kit, source)
        choice, request, files = kit.checked(source, None)
        steps = builder.reviewed(source, choice)
        lock = kit.raw(source / "build.lock")
        verify_set(work, source, args.results, steps, lock)
        interrupted(work, source, steps, choice, request, files, args.results)
        race(work, source, steps, choice, args.results, lock)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("kit", type=Path)
    cli.add_argument("results", type=Path)
    if not os.getuid() or not os.geteuid():
        cli.error("run as a normal user")
    try:
        run(cli.parse_args())
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"result test: {error}")
