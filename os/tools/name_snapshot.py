#!/usr/bin/env python3
"""Verify or prepare a local, pinned list of candidate Nixpkgs names."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile

if __package__:
    from . import image, local_index
else:
    import image
    import local_index


MAX = 2 << 20


def read(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"expected a regular names file: {path}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX:
            raise ValueError(f"invalid names file: {path}")
        data = stream.read(MAX + 1)
        if len(data) != info.st_size:
            raise ValueError(f"names file changed while reading: {path}")
        return data


def verified(path):
    data = read(path)
    pin = (image.nit / "catalog/names.pin").read_text().removesuffix("\n")
    metadata = json.loads((image.nit / "nixpkgs.json").read_bytes())
    revision = metadata.get("rev") if isinstance(metadata, dict) else None
    if not isinstance(revision, str) or pin != f"{revision}\tsha256:{local_index.digest(data)}":
        raise ValueError("attribute names differ from the pin for this Nixpkgs revision")
    return data


def discover(query, target, limit):
    """The snapshot must agree with the checkout and with the compiled Rust client."""
    path = local_index.names_path(image)
    try:
        if not os.path.lexists(path):
            raise ValueError(f"prepare {path} with make nixpkgs-names first")
        verified(path)
        result = sp.run([image.nit_cli, "discover", "--names", path, "--system", target,
                         "--limit", limit, query], stderr=sp.PIPE, timeout=30)
    except (OSError, ValueError, sp.SubprocessError) as error:
        print(f"nixith-vm: {error}", file=sys.stderr)
        return 2
    # Match the signed search interface: empty stdout and status 1 for no match.
    if result.returncode not in (0, 1):
        sys.stderr.buffer.write(result.stderr)
        return 2
    return result.returncode


def include(work):
    data = verified(local_index.names_path(image))
    # Detect a stale or mismatched guest client without ever running foreign ELF.
    pin = (image.nit / "catalog/names.pin").read_bytes().strip()
    if pin not in (work / "boot/bin/nit").read_bytes():
        raise ValueError("update the guest nit client with make nit-offline or make arm64-nit")
    with (work / "packages/etc/nit/nixpkgs.names").open("xb") as out:
        out.write(data)
    with (work / "desktop/bin/interactive").open("a") as out:
        out.write("\necho 'Nixpkgs candidates only: nit discover --limit 5 vim. Offline choices: nit available'\n")


def verify(path):
    data = verified(path)
    # The installed client must recognise both the revision and the wire format.
    image.run(image.nit_cli, "discover", "--names", path, "--limit", "1", "ripgrep")
    return data.split(b"\n", 1)[0].split(b"\t")[2].decode("ascii")


def prepare(path, supplied):
    if os.path.lexists(path):
        print(f"Verified {verify(path)} candidate attributes in {path}")
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / "names"
        with stage.open("xb") as stream:
            if supplied:
                stream.write(read(supplied))
            else:
                sp.run([sys.executable, image.nit / "catalog/names.py"], stdout=stream, timeout=300, check=True)
            stream.flush()
            os.fchmod(stream.fileno(), 0o600)
            os.fsync(stream.fileno())
        count = verify(stage)
        try:
            image.publish(stage, path)
        except FileExistsError:
            count = verify(path)
        print(f"Verified {count} candidate attributes in {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-file", type=Path, help="copy a pinned snapshot without evaluating Nixpkgs")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("use a regular user")
    try:
        prepare(local_index.names_path(image), options.from_file)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"nixpkgs-names: {error}")
