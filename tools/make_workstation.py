#!/usr/bin/env python3
"""Build a self-contained workstation ISO into a new local directory."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

import console_iso as iso
from personal import Once


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path)
    parser.add_argument("--shell", choices=("brush", "busybox"), action=Once, default=None,
                        help="match system.setup.shell or select the login shell when omitted (default: brush)")
    parser.add_argument("--kernshuffle", type=Path, help="trusted local KernShuffle kernel directory")
    parser.add_argument("--uutils", action="store_true", help="use Rust coreutils in interactive shells")
    parser.add_argument("--uutils-extra", action="store_true", help="include all 54 tested interactive uutils commands")
    parser.add_argument("--uutils-profile", type=Path, action=Once, help="Nith selection for the interactive shells")
    parser.add_argument("--first-profile", type=Path)
    parser.add_argument("--system-profile", type=Path, action=Once, help="one Nith Workstation project")
    parser.add_argument("--access-profile", type=Path)
    parser.add_argument("--access-engine", type=Path)
    parser.add_argument("--access-audit", action="store_true", help="include the unprivileged Workstation audit")
    parser.add_argument("--access-nit", type=Path)
    parser.add_argument("--ninit", type=Path)
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build a workstation as an ordinary user")
    if args.system_profile and (args.access_profile or args.uutils_profile or args.uutils or args.uutils_extra):
        parser.error("--system-profile replaces access and uutils selections")
    if args.uutils_profile and (args.uutils or args.uutils_extra):
        parser.error("--uutils-profile replaces built-in command sets")
    if args.access_audit and not args.system_profile:
        parser.error("--access-audit requires --system-profile")
    parent = args.output.parent.resolve(strict=True)
    if os.path.lexists(args.output) or any(parent.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix")):
        parser.error("choose a new destination outside device and system directories")
    with tempfile.TemporaryDirectory(dir=parent, prefix=".workstation-") as scratch:
        medium = Path(scratch) / "media"
        cmd = [sys.executable, "-B", iso.ROOT / "tools/console_install.py", "--workstation", medium]
        # Read the validated Nith setting together with the service graph.
        if args.shell or not args.system_profile:
            cmd.extend(("--shell", args.shell or "brush"))
        if args.access_audit:
            cmd.append("--access-audit")
        if args.uutils_extra:
            cmd.append("--uutils-extra")
        elif args.uutils:
            cmd.append("--uutils")
        for name in ("first_profile", "ninit", "profile", "kernshuffle", "access_profile", "access_engine",
                     "access_nit", "uutils_profile", "system_profile"):
            if (value := getattr(args, name)) is not None:
                cmd.extend(("--" + name.replace("_", "-"), value))
        sp.run(cmd, check=True)
        iso.publish(args.output, medium, iso.WORKSTATION)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"workstation: {error}")
