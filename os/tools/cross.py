#!/usr/bin/env python3
"""Build a diskless x86_64 guest with a separate offline ARM64 package selection."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

import cache
import image
import local_index
from launcher import local_tools


def prepare(work, *, fetch):
    directory = image.source / "configs/console"
    entry = directory / "cross.nith"
    native = directory / "cross.lock"
    requested = ["file", "qemu-user", "ripgrep"]
    local_index.lock_id(native)
    if fetch and not any(name in os.environ for name in local_index.OVERRIDES):
        # A fresh checkout needs a local copy of this exact signed catalogue.
        pins = local_index.pins(image, requested, native)
    else:
        pins = local_index.lock_for(image.nit_cli, image.catalogue(native),
                                    sorted(local_index.pool_for(requested)))
    if pins != native.read_bytes():
        raise ValueError("the local nixpkgs slice does not match cross.lock")
    files = image.catalogue(native)
    arm = work / "arm64.lock"
    arm.write_bytes(local_index.lock_for(image.nit_cli, files, ["hello", "ripgrep"],
                                         target="aarch64-linux"))
    if local_index.lock_id(arm) != local_index.lock_id(native):
        raise ValueError("both platforms must use the same catalogue")
    return entry, arm


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build", type=Path, metavar="NEW_DIR", help="assemble offline without replacing images")
    mode.add_argument("--fetch", action="store_true", help="fetch and verify only missing inputs for both platforms")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    local_tools()
    if options.build and not os.environ.get("BUSYBOX"):
        parser.error("set BUSYBOX to the static x86_64 guest binary")
    with tempfile.TemporaryDirectory(prefix="nixith-cross-") as tmp:
        work = Path(tmp)
        entry, arm = prepare(work, fetch=options.fetch)
        if options.fetch:
            cache.check(True, entry=entry)
            cache.check(True, lock=arm, target="aarch64-linux")
        else:
            image.build(entry, options.build, work / "objects", arm64_lock=arm)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, sp.SubprocessError) as error:
        sys.exit(f"cross: {error}")
