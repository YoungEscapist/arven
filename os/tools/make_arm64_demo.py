#!/usr/bin/env python3
"""Package the committed native ARM64 console as a new offline Linux executable."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import zipfile
import zlib

import arm64_guest
import arm64_runtime as runtime
import image
from launcher import local_tools, root
from make_demo import templates, write


def pack(generation, path, *, saved_digest=None):
    meta = runtime.validate(generation, saved=saved_digest is not None)
    scripts = {name: root / "tools" / ("arm64_guest.py" if name == "__main__.py" else name)
               for name in arm64_guest.PROGRAMS}
    original = {name: script.read_bytes() for name, script in scripts.items()}
    with path.open("xb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(stream, "w") as archive:
            if saved_digest is not None:
                archive.comment = arm64_guest.PREFIX + saved_digest.encode("ascii")
            for name, script in scripts.items():
                write(archive, name, script)
            for name in runtime.LIMITS:
                write(archive, name, generation / name)
        stream.flush()
        os.fchmod(stream.fileno(), 0o700)
        os.fsync(stream.fileno())
    # Check the embedded scripts and all three sealed payloads before publication.
    with ExitStack() as stack:
        loaded, _, _ = arm64_guest.load(path, stack, original, digest=saved_digest)
        if loaded != meta:
            raise ValueError("ARM64 generation changed during packaging")


def build(output):
    if os.path.lexists(output):
        raise ValueError(f"choose a new demo filename: {output}")
    local_tools()
    for variable, folder in (("NIXITH_ARM_TOOLS", "arm-toolchain"),
                             ("NIXITH_ARM_PROGRAMS", "arm-programs"),
                             ("NIT_METADATA_CACHE", "narinfo"), ("NIXITH_CATALOGS", "catalogs")):
        os.environ.setdefault(variable, str(root / "build" / folder))
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp).absolute()
        fixed, generation = work / "templates", work / "generation"
        templates(fixed, native_arm=True)
        image.source = fixed
        import arm64
        arm64.build(generation)
        candidate = work / "demo.pyz"
        pack(generation, candidate)
        checksum = runtime.sha(candidate)
        image.publish(candidate, output)
        print(f"{checksum}  {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="a new .pyz filename in an existing directory")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    try:
        build(args.output)
    except (ValueError, RuntimeError, OSError, sp.SubprocessError, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(f"arm64-demo: {error}")
