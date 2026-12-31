#!/usr/bin/env python3
"""Stage a complete set of independent VM profiles, publish only on success."""
import argparse
import os
from pathlib import Path
import tempfile

import image


def build(directory, graphical, cache, *, tools=False):
    if os.path.lexists(directory):
        raise FileExistsError(f"choose a new set of VM profiles: {directory}")
    if cache.resolve().is_relative_to(directory.resolve()):
        raise ValueError("the cache must be outside the new set of VM profiles")
    directory.parent.mkdir(parents=True, exist_ok=True)
    names = ["ninit", "dinit", "apps"]
    if graphical:
        names += ["iwc", "dwr-rattle"]
    if tools:
        names.append("tools")
    config = image.source / "configs/console"
    with tempfile.TemporaryDirectory(dir=directory.parent) as tmp:
        stage = Path(tmp) / "set"
        for name in names:
            image.build(config / (name + ".nith"), stage / name, cache)
        image.publish(stage, directory)
    print(f"Published {', '.join(names)} in {directory}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--graphical", action="store_true", help="also build the IWC and DWR Rattle examples")
    parser.add_argument("--tools", action="store_true", help="include the pinned package selection example")
    parser.add_argument("--cache", type=Path, default=image.source / "build/objects")
    args = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    build(args.directory, args.graphical, args.cache, tools=args.tools)
