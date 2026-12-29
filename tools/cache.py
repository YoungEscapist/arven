#!/usr/bin/env python3
"""Check or fetch the signed inputs for a locked Nith project without running its packages."""
import argparse
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess as sp
import sys
import tempfile

if __package__:
    from . import image
else:
    import image


MAX_METADATA = 8 * 1024 * 1024  # Match nit/src/narinfo.rs for a single discovery run.
# Match nit/src/install.rs before downloading data the installer will reject.
MAX_OBJECT = 128 << 20
MAX_IMAGE = 1024 << 20


def private(path):
    if not os.path.lexists(path):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError(f"expected a user-owned private archive directory: {path}")


def publish(source, destination):
    """Preserve concurrent files. Metadata and archives can be on different devices."""
    with tempfile.NamedTemporaryFile(dir=destination.parent) as output:
        with source.open("rb") as stream:
            shutil.copyfileobj(stream, output)
        output.flush()
        os.fchmod(output.fileno(), 0o444)
        os.fsync(output.fileno())
        try:
            os.link(output.name, destination)
        except FileExistsError:
            info = destination.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_size != source.stat().st_size
                    or image.sha(destination) != image.sha(source)):
                raise ValueError(f"conflicting cache entry: {destination}") from None


def discover(args, metadata):
    """Use only the frontier of verified roots and dependencies named by nit."""
    return download_metadata(metadata, lambda: image.run(image.nit_cli, "missing", *args))


def download_metadata(metadata, missing):
    """Fill a private staging directory using the verifier's next batch of filenames."""
    downloads = []
    total = 0
    while True:
        names = missing().splitlines()
        if not names:
            return downloads
        if (len(names) + len(downloads) > 4096 or names != sorted(set(names))
                or any(not re.fullmatch(r"[0-9abcdfghijklmnpqrsvwxyz]{32}\.narinfo", name)
                       or os.path.lexists(metadata / name) for name in names)):
            raise ValueError("invalid or repeated metadata request")
        for name in names:
            target = metadata / name
            sp.run(["curl", "-q", "--fail", "--show-error", "--silent", "--max-time", "30",
                    "--max-filesize", "65536", "--retry", "2", "--output", target,
                    "https://cache.nixos.org/" + name], check=True, timeout=110)
            info = target.lstat()
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 65536:
                raise ValueError("unexpected narinfo file")
            total += info.st_size
            if total > MAX_METADATA:
                raise ValueError("metadata download exceeds nit limit")
            downloads.append(target)


def archives_for(closure):
    paths = set()
    total = 0
    for line in closure.splitlines():
        row = line.split("\t")
        if (len(row) != 6 or row[3] != "zstd"
                or not re.fullmatch(r"nar/[01][0-9abcdfghijklmnpqrsvwxyz]{51}\.nar\.zst", row[4])):
            raise ValueError("invalid archive request")
        if not re.fullmatch(r"[1-9][0-9]{0,19}", row[2]):
            raise ValueError("invalid NAR size")
        size = int(row[2])
        if size > MAX_OBJECT or size % 8:
            raise ValueError(f"unsupported NAR size for {row[0]}: {size}")
        # Count each output even if two store paths share one compressed URL.
        total += size
        if total > MAX_IMAGE:
            raise ValueError("uncompressed NAR set exceeds the 1 GiB nit image limit")
        paths.add(Path(row[4]))
    if not paths:
        raise ValueError("empty verified closure")
    return sorted(paths)


def fetch_and_check(closure, args, archives, work):
    # Stage only the signed closure. Cached entries are linked read-only for
    # nit's checks. No unverified download becomes a permanent cache object.
    paths = archives_for(closure)
    private(archives)
    private(archives / "nar")
    with tempfile.TemporaryDirectory(dir=archives) as tmp:
        stage = Path(tmp)
        (stage / "nar").mkdir(mode=0o700)
        missing = []
        for name in paths:
            src = archives / name
            if os.path.lexists(src):
                if not stat.S_ISREG(src.lstat().st_mode):
                    raise ValueError(f"invalid archive: {src}")
                os.link(src, stage / name, follow_symlinks=False)
            else:
                missing.append(name)
        if missing:
            sp.run([sys.executable, image.nit / "tests/fetch-archives.py", stage],
                   text=True, input=closure, check=True, timeout=600)
        image.run(image.nit_cli, "install", "--root", work / "store",
                  "--archives", stage, *args)
        for name in missing:
            publish(stage / name, archives / name)


def check(fetch, *, entry=None, lock=None, target="x86_64-linux"):
    archives = Path(os.environ.get("ARCHIVES", image.nit / "target/archives"))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        if entry is not None:
            image.run(image.nith, "system", entry, work / "config")
            lock = work / "config/nit.lock"
        if lock is None:
            lock = image.source / "configs/console/apps.lock"
        args = image.selection(lock, work, target=target)
        downloads = []
        # Explicit METADATA is a read-only override. Never download into it.
        if fetch and "METADATA" not in os.environ:
            downloads = discover(args, work / "metadata")
        closure = image.run(image.nit_cli, "closure", *args)
        if fetch:
            fetch_and_check(closure, args, archives, work)
            if downloads:
                cache = image.downloaded_metadata()
                private(cache)
                for file in downloads:
                    publish(file, cache / file.name)
        else:
            image.run(image.nit_cli, "install", "--root", work / "store",
                      "--archives", archives, *args)
        print(f"Verified {len(closure.splitlines())} paths from {archives}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="fetch missing narinfo and NARs from cache.nixos.org")
    parser.add_argument("--system", choices=("x86_64-linux", "aarch64-linux"), default="x86_64-linux",
                        help="require this platform in the supplied Nith selection or lock")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--entry", type=Path, help="Nith system entry to check")
    selection.add_argument("--lock", type=Path, help="lock file to check, defaults to apps.lock")
    options = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    try:
        check(options.fetch, entry=options.entry, lock=options.lock, target=options.system)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"cache: {error}")
