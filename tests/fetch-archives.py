"""Populate a development cache from a nit-verified list of Nix archives."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile


def archive_size(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise SystemExit(f"expected a regular file: {path}")
    return info.st_size


def fetch(cache, archive):
    dest = cache / archive
    try:
        size = archive_size(dest)
    except FileNotFoundError:
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            file = Path(tmp) / "download"
            sp.run(["curl", "-q", "--fail", "--show-error", "--silent", "--max-time", "90",
                    "--max-filesize", str(128 * 1024 * 1024), "--retry", "2", "--output", file,
                    "https://cache.nixos.org/" + archive], check=True)
            archive_size(file)
            # A concurrent download may have finished first. Never overwrite
            # its result. nit install verifies the selected bytes afterwards.
            try:
                os.link(file, dest, follow_symlinks=False)
            except FileExistsError:
                pass
            size = archive_size(dest)
    print(f"{archive} ({size} bytes)")


def populate(cache, source):
    records = [line.rstrip("\n").split("\t") for line in source]
    if not records or any(len(row) != 6 or row[3] != "zstd" for row in records):
        raise SystemExit("expected verified nit closure TSV on stdin")
    archives = sorted({row[4] for row in records})
    if any(not re.fullmatch(r"nar/[01][0-9abcdfghijklmnpqrsvwxyz]{51}\.nar\.zst", url)
           for url in archives):
        raise SystemExit("unexpected archive URL")
    for path in (cache, cache / "nar"):
        try:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        except FileExistsError:
            raise SystemExit(f"expected a directory: {path}") from None
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise SystemExit(f"expected a user-owned private archive directory: {path}")
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(partial(fetch, cache), archives))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: nit closure ... | python3 tests/fetch-archives.py ARCHIVES")
    populate(Path(sys.argv[1]), sys.stdin)
