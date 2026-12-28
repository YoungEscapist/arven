#!/usr/bin/env python3
"""Check all signed packages used in the five VM examples, optionally fetch missing NARs."""
import argparse
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile

import image


def check(fetch):
    lock = image.source / "configs/console/apps.lock"
    archives = Path(os.environ.get("ARCHIVES", image.nit / "target/archives"))
    with tempfile.TemporaryDirectory() as work:
        args = image.selection(lock, Path(work))
        closure = image.run(image.nit_cli, "closure", *args)
        if fetch:
            # All URLs have already gone through nit's signature and URL checks.
            # Only the existing NAR fetcher may use the network. Keep it
            # separate from the verifier and the offline build.
            for path in (archives, archives / "nar"):
                path.mkdir(exist_ok=True, parents=True, mode=0o700)
                info = path.lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                    raise ValueError(f"expected a user-owned private archive directory: {path}")
            sp.run([sys.executable, image.nit / "tests/fetch-archives.py", archives],
                   text=True, input=closure, check=True, timeout=600)
        # Verify the decompressed bytes and transitive paths under a new
        # staging root. Never execute a binary from this untrusted directory.
        image.run(image.nit_cli, "install", "--root", Path(work) / "store",
                  "--archives", archives, *args)
        print(f"Verified {len(closure.splitlines())} paths from {archives}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="download only absent NARs from cache.nixos.org")
    options = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    check(options.fetch)
