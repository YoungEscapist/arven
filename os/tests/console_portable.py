#!/usr/bin/env python3
"""Check a trusted local installer zipapp away from the build tree and QEMU."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import warnings
import zipfile


TOOLS = Path(__file__).resolve().parents[1] / "tools"
SOURCES = {"__main__.py": "console_portable.py", "console_runtime.py": "console_runtime.py",
           "uefi_runtime.py": "uefi_runtime.py"}
MEMBERS = {*SOURCES, "disk.raw", "manifest.json", "OVMF_CODE.fd", "OVMF_VARS.fd"}
PREFIX = b"nixith-console-preview-1 "


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def trusted(archive):
    require(sorted(archive.namelist()) == sorted(MEMBERS), archive.namelist())
    for name, source in SOURCES.items():
        require(archive.read(name) == (TOOLS / source).read_bytes(), f"unexpected Python source: {name}")
    manifest = archive.read("manifest.json")
    require(archive.comment == PREFIX + hashlib.sha256(manifest).hexdigest().encode(), archive.comment)


def run(path, work, *args):
    env = {"HOME": str(work), "TMPDIR": str(work), "PATH": str(work / "empty-path"),
           "QEMU": str(work / "no-emulator")}
    return sp.run([sys.executable, "-I", str(path), *args], cwd=work, env=env,
                  stdin=sp.DEVNULL, capture_output=True, timeout=30)


def altered(source, dest, change):
    """Keep the original Python bytes and generate valid ZIP CRCs for each modified payload."""
    with zipfile.ZipFile(source) as zin, zipfile.ZipFile(dest, "x") as zout:
        for info in zin.infolist():
            with zin.open(info) as before, zout.open(info.filename, "w") as after:
                if info.filename == change:
                    after.write(bytes([before.read(1)[0] ^ 1]))
                shutil.copyfileobj(before, after, 1 << 20)
        if change == "extra":
            zout.writestr("extra", b"x")
        elif change == "duplicate":
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Duplicate name.*", category=UserWarning)
                zout.writestr("manifest.json", b"x")
        zout.comment = zin.comment


def exercise(work, original):
    bundle = work / "Установщик NixithOS.pyz"
    shutil.copyfile(original, bundle)
    with zipfile.ZipFile(bundle) as archive:
        trusted(archive)
    status = bundle.stat()
    result = run(bundle, work, "--check")
    require(result.returncode == 0 and b"Linux 7.4.0" in result.stdout and b"disk.raw" in result.stdout,
            (result.returncode, result.stdout, result.stderr))
    for arg in ("--disk", "--network", "--extract", "--ch"):
        option = run(bundle, work, arg)
        require(option.returncode == 2 and b"Traceback" not in option.stderr, (arg, option.stderr))
    for change, message in (("disk.raw", b"digest"), ("OVMF_VARS.fd", b"digest"),
                            ("extra", b"archive members"), ("duplicate", b"archive members"),
                            ("manifest.json", b"manifest checksum")):
        bad = work / "modified.pyz"
        altered(bundle, bad, change)
        result = run(bad, work, "--check")
        require(result.returncode != 0 and message in result.stderr and b"Traceback" not in result.stderr,
                (change, result.returncode, result.stdout, result.stderr))
        bad.unlink()
    require(list(work.iterdir()) == [bundle] and bundle.stat().st_ctime_ns == status.st_ctime_ns,
            "the portable preview wrote to its input or working directory")
    print("PASS isolated installer --check, no host tools, four rejected flags, five corrupted archives")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="console-portable-", dir="/dev/shm") as temp:
        exercise(Path(temp), args.bundle.resolve())
