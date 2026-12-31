#!/usr/bin/env python3
"""Round trip the fixed QEMU network through two independent UEFI installations."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run(work, args):
    common = ["--firmware", args.firmware]
    if args.font:
        common += ["--font", args.font]
    if args.tcg:
        common.append("--tcg")
    env = dict(os.environ, NIXITH_SYSTEM_R10="1", NIXITH_SYSTEM_TOOLS="1", NIXITH_DEFAULT_CONSOLE="1",
               NIXITH_TEST_NINIT=str(args.ninit), NIXITH_TEST_ENGINE=str(args.engine))
    # Real connection settings never enter this test. Only the exact four
    # expected public files are allowed out of the first throwaway VM.
    first, second = work / "first", work / "media"
    sp.run([sys.executable, "-B", ROOT / "tests/vm_installer_region.py", args.directory, *common,
            "--screens", first], env=env, check=True, cwd=ROOT, timeout=1800)
    entry = first / "transferred/next.nith"
    sp.run([sys.executable, "-B", ROOT / "tools/make_workstation.py", second, "--shell", "busybox",
            "--system-profile", entry, "--ninit", args.ninit, "--profile", args.profile,
            "--kernshuffle", args.kernshuffle, "--access-engine", args.engine,
            "--access-nit", args.nit, "--access-audit"], check=True, cwd=ROOT, timeout=600)
    sp.run([sys.executable, "-B", ROOT / "tests/workstation_access_image.py", second,
            "--system-profile", entry, "--ninit", args.ninit, "--engine", args.engine,
            "--nit", args.nit, "--access-audit"], check=True, cwd=ROOT, timeout=360)
    for mode in ("static", "manual", "dhcp"):
        sp.run([sys.executable, "-B", ROOT / "tests/vm_workstation_ipv4.py", second,
                *common, "--screens", work / mode], check=True, cwd=ROOT, timeout=1800,
               env=dict(env, NIXITH_IPV4_TEST=mode))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    for name in ("ninit", "profile", "kernshuffle", "engine", "nit"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--tcg", action="store_true")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal build account")
    os.umask(0o077)
    for key, value in vars(options).items():
        if isinstance(value, Path):
            setattr(options, key, value.absolute())
    if options.screens is None:
        with tempfile.TemporaryDirectory(prefix="ipv4-rebuild-") as directory:
            run(Path(directory), options)
    else:
        options.screens.mkdir(mode=0o700)
        run(options.screens, options)
