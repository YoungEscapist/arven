#!/usr/bin/env python3
"""Compare the disposable verifier with the pinned System r12 release, without booting it."""
from contextlib import ExitStack
from pathlib import Path
import argparse
import json
import mmap
import os
import stat
import tempfile

import workstation_verify as fixture
import workstation_access_image as media
import console_runtime as console
from workstation_access_image import content, require, sha, iso

ROOT = fixture.ROOT
REFERENCE = ROOT / "docs/results/workstation-7.4/system-r12.sha256"


def scan(directory, *, stock):
    with ExitStack() as stack:
        if stock:
            disk, details = iso.read_image(directory, stack, iso.WORKSTATION, complete=True,
                                           trusted_sums=REFERENCE.read_bytes())
            raw = json.loads((directory / "BUILD.json").read_bytes())["workstation"]
            hashes = raw["sha256"]
        else:
            disk, details = console.verified(directory, stack, "install")
            raw, hashes, _ = console.parse_manifest((directory / "manifest.json").read_bytes(), "install")
        require(raw["version"] == "7.4.0" and raw["edition"] == "workstation", "wrong lab edition")
        meta = raw["kernshuffle"]
        require(meta["kernel"] == hashes["kernel"], "unexpected kernel")
        with mmap.mmap(disk, 0, access=mmap.ACCESS_READ) as image:
            blob = media.installer_ramfs(image, hashes["initrd"])
        with media.decompress(blob) as outer:
            files = media.inventory(outer)
            media.check_init(outer, files)
            media.release_login(outer, files)
            esp = content(outer, files, media.ESP, stat.S_IFREG | 0o644)
            require(sha(esp) == details["esp"]["sha256"], "wrong ESP")
            offset, length = meta["initrd_offset"], meta["initrd_bytes"]
            blob = esp[offset:offset+length]
            require(len(blob) == length and sha(blob) == details["system_template"]["initrd"],
                    "wrong installed template")
            del esp
            installer = fingerprint(outer, files)
            del installer[media.ESP]
        with media.decompress(blob) as inner:
            if stock:
                files = media.inventory(inner)
                media.release_login(inner, files)
            else:
                files = media.layer_files(inner)
                for guard in (lambda: media.inventory(inner), lambda: media.release_login(inner, files)):
                    try:
                        guard()
                    except ValueError as error:
                        require("authentication lab content" in str(error) or "unexpected test PAM" in str(error),
                                "wrong rejection reason")
                    else:
                        raise ValueError("the release check accepted test verification")
            media.check_init(inner, files)
            return hashes["kernel"], installer, fingerprint(inner, files)


def fingerprint(data, files):
    return {name: (mode, sha(data[start:end])) for name, (mode, start, end) in files.items()}


def same(label, a, b):
    if a != b:
        changed = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
        raise ValueError(f"{label} mismatch: {len(changed)} items {changed[:16]!r}")


def check(args):
    fixture.verify_tools(args.tools)
    kernel, base, expected = scan(args.reference, stock=True)
    actual_kernel, installer, actual = scan(args.directory, stock=False)
    require(actual_kernel == kernel, "test kernel differs from System r12")
    same("installer", base, installer)
    print("PASS System r12 installer and exact KernShuffle Linux 7.4.0")
    original = fixture.workstation_system.compile_project(
        fixture.BASE, ROOT / "build/nith-host", args.ninit, args.engine)
    project = fixture.project(original, ROOT / "build/nith-host", args.ninit)

    def put(name, data, mode=0o644):
        expected[name.encode()] = (stat.S_IFREG | mode, sha(data))

    for name in ("etc/nixith/console.nith", "etc/nixith/system/workstation.nith"):
        put(name, project.sources["workstation.nith"])
    for name, payload in project.units.items():
        put("etc/nixith/console-units/" + name, payload)
    for folder in (fixture.CONFIG, fixture.RUNTIME):
        expected[folder.encode()] = (stat.S_IFDIR | 0o755, sha(b""))
    for name, unit in fixture.policy(args.variant).items():
        put(f"{fixture.CONFIG}/{name}", unit.encode(), 0o444)
    with tempfile.TemporaryDirectory() as work:
        for name, source in fixture.SOURCES.items():
            put(f"{fixture.RUNTIME}/{name}", fixture.stripped(source, Path(work) / name), 0o555)
    put(f"{fixture.RUNTIME}/{fixture.PROVIDER}", (args.tools / fixture.PROVIDER).read_bytes(), 0o555)
    if args.variant in fixture.CHANGES:
        put(f"{fixture.RUNTIME}/{fixture.CHANGE}", fixture.change_module(args.variant), 0o555)
    put(f"bin/{fixture.VERIFIER}", (args.tools / fixture.VERIFIER).read_bytes(), 0o755)
    put(f"libexec/nixith/{fixture.SERVER}", (args.tools / fixture.SERVER).read_bytes(), 0o700)
    same("installed fixture", expected, actual)
    print("PASS", args.variant, len(actual), "entries, exact diff against r12, unchanged login and policy")
    print("PASS ordinary release checks reject the verifier, no set-ID or executable action")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--variant", choices=fixture.VARIANTS, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--ninit", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    require(os.getuid() and os.geteuid(), "use an ordinary user")
    check(parser.parse_args())
