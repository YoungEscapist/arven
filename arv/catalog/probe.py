#!/usr/bin/env python3
"""Evaluate exact local Nixpkgs attributes. This supplies no package trust or cache status."""
import json
from pathlib import Path
import subprocess as sp
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import local  # noqa: E402


REJECTED = ("missing", "not-package", "unavailable", "unsupported")


def probe(names):
    if not 1 <= len(names) <= 16:
        raise ValueError("expected 1 to 16 top-level package names")
    if not all(isinstance(name, str) and local.NAME.fullmatch(name) for name in names):
        raise ValueError("invalid top-level package name")
    if len(set(names)) != len(names):
        raise ValueError("duplicate package name")
    names = sorted(names)
    revision, source = local.pinned_source()
    expression = str(local.HERE / "probe.nix")
    raw = local.invoke("nix", "--extra-experimental-features", "nix-command", "--store", "dummy://",
                       "--offline", "eval", "--read-only", "--restrict-eval", "--option", "allowed-uris", "",
                       "--option", "allow-import-from-derivation", "false", "-I", source, "-I", expression,
                       "--json", "--file", expression, "--argstr", "source", source,
                       "--argstr", "namesJSON", json.dumps(names, separators=(",", ":")), "rows")
    rows = json.loads(raw)
    expected = [(s, name) for s in local.SYSTEMS for name in names]
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ValueError("incomplete platform or attribute list")
    for row, (system, name) in zip(rows, expected, strict=True):
        if not isinstance(row, list) or len(row) != 5 or row[:2] != [system, name]:
            raise ValueError(f"invalid probe row for {system} {name}")
        status, version, path = row[2:]
        if status == "evaluated" and isinstance(version, str) and isinstance(path, str):
            # Keep the same grammar as local.py. Never expose an unusable output.
            if not local.VERSION.fullmatch(version) or not local.OUTPUT.fullmatch(path):
                row[2:] = ["unsupported", None, None]
        elif status not in REJECTED or version is not None or path is not None:
            raise ValueError(f"invalid probe result for {system} {name}")
    return {"revision": revision, "rows": rows}


if __name__ == "__main__":
    try:
        result = probe(sys.argv[1:])
        sys.stdout.buffer.write((json.dumps(result, separators=(",", ":")) + "\n").encode("ascii"))
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"nit probe: {error}")
