#!/usr/bin/env python3
"""Exercise a Linux 7.4 guest on its serial console."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from guest import Serial, boot, check, machine  # noqa: E402,F401


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    boot(args.directory, not args.offline, args.verbose)
