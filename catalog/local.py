#!/usr/bin/env python3
"""Print a nit-index-v1 slice from the pinned, already local nixpkgs tree."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys


HERE = Path(__file__).resolve().parent
SYSTEMS = ("aarch64-linux", "x86_64-linux")
MAX_BYTES = 1 << 20
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}")
STORE = r"/nix/store/[0-9abcdfghijklmnpqrsvwxyz]{32}-"
OUTPUT = re.compile(STORE + r"[A-Za-z0-9][A-Za-z0-9._+?=-]{0,127}")


def invoke(*args):
    # No user Nix settings, overlays or ambient registry. The dummy store
    # cannot write derivations, realise packages or connect to a daemon.
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": "/var/empty/nit",
           "NIX_CONF_DIR": "/var/empty", "NIX_USER_CONF_FILES": "/dev/null", "NIX_PATH": ""}
    result = sp.run(args, stdin=sp.DEVNULL, stdout=sp.PIPE, env=env, timeout=90, check=True)
    if len(result.stdout) > MAX_BYTES:
        raise ValueError("evaluator output exceeds 1 MiB")
    return result.stdout


def pinned_source():
    pin = json.loads((HERE.parent / "nixpkgs.json").read_bytes())
    if not isinstance(pin, dict):
        raise ValueError("invalid nixpkgs pin")
    revision, digest = pin.get("rev"), pin.get("sha256")
    if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("invalid nixpkgs revision")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256-[a-zA-Z0-9+/]{43}=", digest):
        raise ValueError("expected an SRI sha256 for nixpkgs")
    path = invoke("nix-store", "--store", "dummy://", "--print-fixed-path",
                  "--recursive", "sha256", digest, "source").decode("ascii").removesuffix("\n")
    if not re.fullmatch(STORE + "source", path):
        raise ValueError("invalid fixed source path")
    try:
        mode = Path(path).lstat().st_mode
    except FileNotFoundError:
        raise ValueError(f"pinned nixpkgs is unavailable locally: {path}") from None
    if not stat.S_ISDIR(mode) or mode & 0o222:
        raise ValueError("expected a read-only nixpkgs store directory")
    return revision, path


def generate(names):
    if not 1 <= len(names) <= 128:
        raise ValueError("expected 1 to 128 top-level package names")
    if not all(NAME.fullmatch(name) for name in names):
        raise ValueError("invalid top-level package name")
    if len(set(names)) != len(names):
        raise ValueError("duplicate package name")
    names = sorted(names)
    revision, source = pinned_source()
    expression = str(HERE / "local.nix")
    raw = invoke("nix", "--extra-experimental-features", "nix-command", "--store", "dummy://",
                 "--offline", "eval", "--read-only", "--restrict-eval", "--option", "allowed-uris", "",
                 "--option", "allow-import-from-derivation", "false", "-I", source, "-I", expression,
                 "--json", "--file", expression, "--argstr", "source", source,
                 "--argstr", "namesJSON", json.dumps(names, separators=(",", ":")), "index")
    rows = json.loads(raw)
    expected = [(s, name) for s in SYSTEMS for name in names]
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ValueError("incomplete platform or package list")
    lines = [f"nit-index-v1\t{revision}\t{len(rows)}\n"]
    for row, (system, name) in zip(rows, expected, strict=True):
        if (not isinstance(row, list) or len(row) != 4 or row[:2] != [system, name]
                or not all(isinstance(s, str) for s in row)
                or not VERSION.fullmatch(row[2]) or not OUTPUT.fullmatch(row[3])):
            raise ValueError(f"unsupported nit-index-v1 record for {system} {name}")
        lines.append("\t".join(row) + "\n")
    data = "".join(lines).encode("ascii")
    if len(data) > MAX_BYTES:
        raise ValueError("index exceeds 1 MiB")
    return data


if __name__ == "__main__":
    try:
        sys.stdout.buffer.write(generate(sys.argv[1:]))
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"nit local: {error}")
