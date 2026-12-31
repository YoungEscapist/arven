#!/usr/bin/env python3
"""Verify authenticated source + cache subsets without executing any package on the host."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import tempfile

import vm_source_profile as profile
from source_case import cli, require


def flip(file):
    with file.open("r+b") as stream:
        first = stream.read(1)
        stream.seek(0)
        stream.write(bytes([first[0] ^ 1]))


def exercise(work, args):
    root, case = profile.inputs(work, args)
    user = work / "image"
    meta, inputs = root / "etc/nit", root / "input"
    cache = inputs / "cache"
    source = cli(args.nit, meta, inputs, args.system)[2:]
    extra = ["--cache", cache, "--binary", "hello"]

    def invoke(verb, *operation, reject=False, options=extra):
        command = [args.nit, verb]
        if verb == "source-image":
            command.append("--empty")
        command.extend(["--root", user, *source, *options])
        if operation:
            command.extend(["--", *operation])
        reply = sp.run(command, capture_output=True, timeout=30)
        require(reply.returncode == (2 if reject else 0), f"{verb} unexpected status {reply.returncode}: "
                + reply.stderr.decode("utf-8", "replace")[:320])
        if reject:
            require(not reply.stdout, "unexpected stdout on rejection")
        return reply.stdout

    def pristine():
        require(not user.exists() and not list(work.glob(".nit-source-image-*")), "partial publication")

    for options in (extra[:2], extra[2:], [*extra[:2], "--binary", "unknown"], [*extra, *extra]):
        invoke("source-image", options=options, reject=True)
        pristine()
    # Corrupted binary payload and untrusted narinfo must both fail cleanly.
    for folder in ("metadata", "nar"):
        item = min((cache / folder).iterdir(), key=lambda p: p.stat().st_size)
        flip(item)
        invoke("source-image", reject=True)
        pristine()
        flip(item)
    invoke("source-image")
    require((user / ".nit-origin.lock").read_bytes() == (meta / "available.lock").read_bytes(),
            "binary and source did not share one origin lock")
    # Operations after install only need the signed metadata and the installed files.
    (cache / "nar").rename(work / "discarded")
    invoke("source-verify")
    invoke("source-verify", reject=True, options=[])
    link = user / "profile"

    def selected():
        return {p.name for p in (link / "bin").iterdir()}

    require(not selected(), "missing empty generation")
    for mode, names in (("binary", {"hello"}), ("available", {"hello", "xxd"}), ("source", {"xxd"})):
        lock = meta / (mode + ".lock")
        before = link.readlink()
        invoke("source-profile", "plan", lock)
        require(before == link.readlink(), "plan changed generation")
        invoke("source-profile", "select", lock)
        require(selected() == names, "incorrect selected commands")
        invoke("source-profile", "verify")
    invoke("source-profile", "switch", "3")
    require(selected() == {"hello", "xxd"}, "switch lost a package")
    # Ordinary profile commands cannot switch a mixed image without its proof inputs.
    unchecked = sp.run([args.nit, "switch", "--root", user, "1"],
                       capture_output=True, timeout=5)
    require(unchecked.returncode == 2 and b"requires source-profile" in unchecked.stderr
            and selected() == {"hello", "xxd"}, "ordinary command changed mixed image")
    invoke("source-profile", "switch", "1")
    require(not selected(), "switch did not restore the empty selection")
    stable = link.readlink()
    generations = sorted((user / "profiles").iterdir())
    bad = work / "invalid.lock"
    bad.write_bytes((meta / "source.lock").read_bytes().replace(b"xxd-include", b"xxd-forgery"))
    invoke("source-profile", "select", bad, reject=True)
    require(stable == link.readlink(), "selected an untrusted lock")
    store = user / "nix/store"
    record = next((cache / "metadata").iterdir())
    for item in (store / Path(case.target.binary[2]).name / "bin/hello",
                 store / Path(case.out).name / "bin/xxd", record):
        require(item.is_file() and not item.is_symlink(), "expected a private fixture file")
        saved = item.stat().st_mode & 0o777
        item.chmod(0o600)
        flip(item)
        item.chmod(saved)
        invoke("source-verify", reject=True)
        invoke("source-profile", "switch", "3", reject=True)
        invoke("source-profile", "select", meta / "binary.lock", reject=True)
        require(stable == link.readlink() and sorted((user / "profiles").iterdir()) == generations,
                "corrupt content changed generations")
        item.chmod(0o600)
        flip(item)
        item.chmod(saved)
    invoke("source-verify")
    print("PASS", args.system, "signed source + cache, four subsets, switch and verification without archives")
    print("PASS unsigned switch, invalid lock, cache, metadata and inactive store changes rejected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--nit", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    profile.build.target_options(parser)
    parser.set_defaults(mixed=True)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o022)
    with tempfile.TemporaryDirectory(prefix="mixed-inputs-") as directory:
        exercise(Path(directory), args)
