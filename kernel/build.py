#!/usr/bin/env python3
"""Build a matched Linux 7.4 and Linux-TKG pair for the x86_64 QEMU tests.

No host installation, profile switch, disk image, or network access. The caller
supplies pinned source files and a new work directory on a local filesystem.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent / "tools"))
import image  # noqa: E402

revision = "f5b7a927c5778deb3b80e6b26ffeab937849d4c5"
archive = "linux-7.4.tar.xz"
pins = {
    archive: "59e4a4492710120c2bbbb4308a230137d40e5c3addfda656ef443153f02c5db6",
    "0003-glitched-base.patch": "e9dde96373ed5d6441e280c97412f2e2c2f752248772b4e737e74c5c8e55d5c6",
    "0003-glitched-cfs.patch": "0e927e8967f2112ce6928eec28d5706bc3e0dc29d08365701368cdd9d340093e",
    "0003-glitched-eevdf-additions.patch": "bf78c90f6b55cdca31584012264ae86b4b88a4fe1d67157f85324ee9ca31fc6f",
}


def verify(inputs):
    for name, digest in pins.items():
        path = inputs / name
        if not stat.S_ISREG(path.lstat().st_mode) or image.sha(path) != digest:
            raise ValueError(f"wrong Linux 7.4 source: {name}")


def patch(source, inputs):
    # Apply each file in full. A dry-run of multi-patch files does not handle
    # later diffs that depend on earlier edits to the same file.
    for name in pins:
        if name == archive:
            continue
        with (inputs / name).open("rb") as stream:
            sp.run(["patch", "-p1", "--batch", "--forward", "--fuzz=2",
                    "--no-backup-if-mismatch"], cwd=source, stdin=stream, check=True)


def options(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines()
                if line.startswith("CONFIG_"))


def config_check(config, tkg):
    settings = options(config)
    required = options(here / "guest.config")
    missing = [k for k, v in required.items() if settings.get(k) != v]
    if tkg and settings.get("CONFIG_ZENIFY") != "y":
        missing.append("CONFIG_ZENIFY")
    if missing:
        raise ValueError(f"unavailable VM settings: {missing}")


def build(directory, jobs, tkg):
    src, out = directory / "linux-7.4", directory / "out"
    config = directory / ("tkg.config" if tkg else "plain.config")
    config.write_text((here / "guest.config").read_text() + (
        'CONFIG_ZENIFY=y\nCONFIG_LOCALVERSION="-tkg"\n' if tkg else ""))
    env = dict(os.environ, KCONFIG_ALLCONFIG=str(config), KBUILD_OUTPUT=str(out),
               KBUILD_BUILD_TIMESTAMP="Mon Dec 28 00:00:00 UTC 2026",
               KBUILD_BUILD_USER="nixith", KBUILD_BUILD_HOST="vm", KBUILD_BUILD_VERSION="1")
    cmd = ["make", "-j" + str(jobs), "-C", src]
    sp.run([*cmd, "allnoconfig"], env=env, check=True)
    config_check(out / ".config", tkg)
    if tkg:
        old, new = options(directory / "plain/config"), options(out / ".config")
        delta = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
        unexpected = delta - {"CONFIG_LOCALVERSION", "CONFIG_ZENIFY"}
        if unexpected:
            raise ValueError(f"other enabled options differ: {sorted(unexpected)}")
    sp.run([*cmd, "bzImage", "modules"], env=env, check=True)
    save(directory, tkg)


def save(directory, tkg):
    out = directory / "out"
    config_check(out / ".config", tkg)
    name = "tkg" if tkg else "plain"
    bz = out / "arch/x86/boot/bzImage"
    release = image.kernel_version(bz)
    if release != ("7.4.0-tkg" if tkg else "7.4.0"):
        raise ValueError(f"unexpected release {release}")
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        dest = Path(tmp) / name
        modules = dest / "modules" / release
        modules.mkdir(parents=True)
        for src, dst in ((bz, dest / "bzImage"), (out / ".config", dest / "config"),
                         (out / "modules.builtin", modules / "modules.builtin")):
            shutil.copyfile(src, dst)
        for row in (out / "modules.order").read_text().splitlines():
            rel = Path(row).with_suffix(".ko")
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"unexpected module path {row}")
            target = modules / "kernel" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out / rel, target)
        metadata = dict(release=release, source=pins[archive],
                        config=image.sha(dest / "config"), kernel=image.sha(dest / "bzImage"),
                        patches={k: v for k, v in pins.items() if tkg and k != archive},
                        tkg=revision if tkg else None)
        (dest / "provenance.json").write_text(json.dumps(metadata, indent=2) + "\n")
        image.publish(dest, directory / name)
        print(f"Saved {name}: {release} {metadata['kernel']}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, help="directory with the pinned tarball and patches")
    parser.add_argument("work", type=Path, help="new directory for source, objects and results")
    parser.add_argument("-j", "--jobs", type=int, default=3)
    args = parser.parse_args()
    if os.getuid() == 0 or args.jobs < 1:
        parser.error("build as a regular user with at least one job")
    inputs = args.inputs.resolve(strict=True)
    verify(inputs)
    args.work.mkdir(mode=0o700, parents=True)
    work = args.work.resolve(strict=True)
    sp.run(["tar", "-xf", inputs / archive, "--no-same-owner", "-C", work], check=True)
    build(work, args.jobs, False)
    patch(work / "linux-7.4", inputs)
    build(work, args.jobs, True)


if __name__ == "__main__":
    main()
