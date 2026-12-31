#!/usr/bin/env python3
"""Exercise the fixed Workstation handoff without reading existing VM directories."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import workstation_release as release


def reject(call, *args):
    try:
        call(*args)
    except (OSError, ValueError):
        return
    raise AssertionError(f"accepted invalid release path: {args}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o077)
    expected = release.verify(args.folder)
    with tempfile.TemporaryDirectory(prefix="nx-dist-", dir="/dev/shm") as folder:
        root = Path(folder)
        kit = root / "kit"
        shutil.copytree(args.folder, kit, copy_function=shutil.copyfile)
        archive = root / "test.tar.gz"
        reject(release.stage, kit)
        reject(lambda: release.stage(root / "ambiguous", kit / "media", tui=kit / "media"))
        reject(lambda: release.stage(root / "mixed", kit / "media", access=kit / "media"))
        reject(lambda: release.stage(root / "two", tui=kit / "media", access=kit / "media"))
        reject(release.export, kit, kit / "inner.tar.gz")
        for extra in ("disk.nx", "media/other", "screens/private.png"):
            path = kit / extra
            path.write_bytes(b"fixture")
            reject(release.export, kit, archive)
            assert not archive.exists()
            path.unlink()
        screens = sorted(kit.glob("screens/*.png"))
        assert screens, "missing release screenshots"
        for key in ("run.pyz", "README.ru.md", "SHA256SUMS", *(p.relative_to(kit) for p in screens)):
            path = kit / key
            before = path.read_bytes()
            path.write_bytes(before + b"x")
            reject(release.verify, kit)
            path.write_bytes(before)
            linked = root / "outside"
            linked.hardlink_to(path)
            reject(release.verify, kit)
            linked.unlink()
            path.rename(linked)
            path.symlink_to(linked)
            reject(release.verify, kit)
            path.unlink()
            linked.rename(path)
        archive.write_bytes(b"reservation")
        reject(release.export, kit, archive)
        assert archive.read_bytes() == b"reservation"
        assert release.verify(kit) == expected
        assert hashlib.sha256((kit / "SHA256SUMS").read_bytes()).hexdigest() == expected
    print("PASS release excludes personal state, modified or linked files, nested output and existing paths")


if __name__ == "__main__":
    main()
