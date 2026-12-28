#!/usr/bin/env python3
"""List searchable top-level attributes from the pinned local Nixpkgs tree."""
import json
from pathlib import Path
import subprocess as sp
import sys

# Import the sibling evaluator without writing a bytecode cache in the checkout.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import local  # noqa: E402


MAX_NAMES = 65536
MAX_BYTES = 2 << 20


def attributes(source, system):
    expression = str(local.HERE / "names.nix")
    raw = local.invoke("nix", "--extra-experimental-features", "nix-command", "--store", "dummy://",
                       "--offline", "eval", "--read-only", "--restrict-eval", "--option", "allowed-uris", "",
                       "--option", "allow-import-from-derivation", "false", "-I", source, "-I", expression,
                       "--json", "--file", expression, "--argstr", "source", source,
                       "--argstr", "system", system, "names")
    names = json.loads(raw)
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ValueError(f"invalid attribute list for {system}")
    return {name for name in names if local.NAME.fullmatch(name)}


def generate():
    revision, source = local.pinned_source()
    labels = {}
    for system in local.SYSTEMS:
        names = attributes(source, system)
        if not names:
            raise ValueError(f"no searchable attributes for {system}")
        for name in names:
            labels[name] = "both" if name in labels else system
        if len(labels) > MAX_NAMES:
            raise ValueError("name count exceeds 65536")
    data = bytearray(f"nit-names-v1\t{revision}\t{len(labels)}\n", "ascii")
    # local.NAME accepts ASCII only, so lexicographic and byte ordering agree.
    for name in sorted(labels):
        data.extend(f"{name}\t{labels[name]}\n".encode("ascii"))
        if len(data) > MAX_BYTES:
            raise ValueError("name list exceeds 2 MiB")
    return bytes(data)


if __name__ == "__main__":
    try:
        if len(sys.argv) != 1:
            raise ValueError("usage: python3 catalog/names.py")
        sys.stdout.buffer.write(generate())
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"nit names: {error}")
