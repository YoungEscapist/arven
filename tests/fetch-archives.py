"""Populate a development cache from a nit-verified list of Nix archives."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile


def fetch(archive):
    if not re.fullmatch(r"nar/[01][0-9abcdfghijklmnpqrsvwxyz]{51}\.nar\.zst", archive):
        raise SystemExit("unexpected archive URL")
    dest = cache / archive
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            file = Path(tmp) / "download"
            sp.run(["curl", "-q", "--fail", "--show-error", "--silent", "--max-time", "90",
                    "--max-filesize", str(128 * 1024 * 1024), "--retry", "2", "--output", file,
                    "https://cache.nixos.org/" + archive], check=True)
            file.replace(dest)
    print(f"{archive} ({dest.stat().st_size} bytes)")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: nit closure ... | python3 tests/fetch-archives.py ARCHIVES")
    cache = Path(sys.argv[1])
    (cache / "nar").mkdir(parents=True, exist_ok=True)
    records = [line.rstrip("\n").split("\t") for line in sys.stdin]
    if not records or any(len(row) != 6 or row[3] != "zstd" for row in records):
        raise SystemExit("expected verified nit closure TSV on stdin")
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(fetch, sorted(set(row[4] for row in records))))
