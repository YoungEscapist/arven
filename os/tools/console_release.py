#!/usr/bin/env python3
"""Stage an offline tester handoff from reviewed files only. Never copy a VM collection."""
import argparse
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile

import console_iso as iso
import console_kit as kit
import personal


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/results/console-7.4"
LIST = ASSETS / "release.sha256"
GUIDE = "README.ru.md"
SUMS = "SHA256SUMS"
SCREENSHOTS = ("diagnostic.png", "installed.png", "external-first.png", "external-second.png")
KITS = {
    "terminal": ("console-alpha-7.4", kit.PROGRAM, kit.SIZE),
    "installer": ("console-iso-7.4", iso.INSTALL.name, iso.SIZE),
    "diagnostic": ("diagnostic-iso-7.4", iso.DIAGNOSTIC.name, iso.SIZE),
}
DIRECTORIES = {*KITS, "screens"}
LENGTHS = {f"{key}/{name}": length for key, (_, name, length) in KITS.items()}


def inputs():
    # Keep paths independent of all manifests, including the checksum list.
    files = {GUIDE: ASSETS / (GUIDE + ".in")}
    files.update({f"screens/{name}": ASSETS / name for name in SCREENSHOTS})
    for key, (folder, payload, _) in KITS.items():
        for name in (payload, GUIDE, "BUILD.json", SUMS):
            files[f"{key}/{name}"] = ROOT / "build" / folder / name
    return files


def directory(path, expected):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError(f"expected a user-owned release directory at {path.name}")
    if set(os.listdir(path)) != set(expected):
        raise ValueError(f"missing or extra release files under {path.name}, keep personal data separate")


def size(key, path):
    if key in LENGTHS:
        return LENGTHS[key]
    length = path.lstat().st_size
    if not 0 < length <= 64 << 10:
        raise ValueError(f"unexpected metadata size for {key}")
    return length


def catalog():
    # This file lives in the source tree. Never regenerate it from a supplied kit.
    with kit.regular(LIST, size(SUMS, LIST)) as stream:
        return stream.read((64 << 10) + 1)


def verify(folder):
    directory(folder, {*DIRECTORIES, GUIDE, SUMS})
    for key, (_, payload, _) in KITS.items():
        directory(folder / key, (payload, GUIDE, SUMS, "BUILD.json"))
    directory(folder / "screens", SCREENSHOTS)
    trusted = catalog()
    with kit.regular(folder / SUMS, len(trusted)) as stream:
        if stream.read(len(trusted) + 1) != trusted:
            raise ValueError("the release checksum list differs from the reviewed version")
    lines = []
    for key in sorted(inputs()):
        path = folder / key
        with kit.regular(path, size(key, path)) as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        lines.append(f"{digest}  {key}\n")
    if "".join(lines).encode("ascii") != trusted:
        raise ValueError("release files differ from the reviewed version")


def stage(folder):
    parent = folder.parent.resolve(strict=True)
    if os.path.lexists(folder) or any(parent.is_relative_to(base) for base in ("/dev", "/sys", "/proc", "/nix")):
        raise ValueError("choose a new release folder in your working directory")
    for name, payload, _ in KITS.values():
        directory(ROOT / "build" / name, (payload, GUIDE, SUMS, "BUILD.json"))
    with tempfile.TemporaryDirectory(dir=parent, prefix=".nx-release-") as work:
        candidate = Path(work) / "release"
        candidate.mkdir(mode=0o700)
        for key in DIRECTORIES:
            (candidate / key).mkdir(mode=0o700)
        for key, source in {**inputs(), SUMS: LIST}.items():
            output = candidate / key
            kit.duplicate(source, output, size(key, source))
            output.chmod(0o400)
        verify(candidate)
        personal.publish(candidate, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--check", action="store_true", help="verify the handoff without running any payload")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("stage and verify a release as an ordinary user")
    if args.check:
        verify(args.folder)
    else:
        stage(args.folder)
    print(f"Verified NixithOS Next console alpha, {len(inputs()) + 1} files, Linux 7.4.0")
    print(f"{hashlib.sha256(catalog()).hexdigest()}  {args.folder / SUMS}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"console release: {error}")
