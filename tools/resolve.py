"""Inspect exact package choices without creating a project, issuing keys or fetching."""
import json
import re
import subprocess as sp
import sys

if __package__:
    from . import local_index
else:
    import local_index


NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}")
OUTPUT = re.compile(r"/nix/store/[0-9abcdfghijklmnpqrsvwxyz]{32}-[A-Za-z0-9][A-Za-z0-9._+?=-]{0,127}")
NEGATIVE = ("missing", "not-package", "unsupported", "unavailable")
MAX_NAMES = 16


def decode(raw, revision, names):
    if not 0 < len(raw) <= 65536:
        raise ValueError("unexpected Nixpkgs probe output size")
    document = json.loads(raw)
    if (not isinstance(document, dict) or set(document) != {"revision", "rows"}
            or document["revision"] != revision or not isinstance(document["rows"], list)):
        raise ValueError("invalid or outdated Nixpkgs probe response")
    expected = [(s, n) for s in sorted(local_index.TARGETS) for n in sorted(names)]
    if len(document["rows"]) != len(expected):
        raise ValueError("incomplete platform or package list")
    result = {}
    for pair, row in zip(expected, document["rows"], strict=True):
        if not isinstance(row, list) or len(row) != 5 or row[:2] != list(pair):
            raise ValueError("unexpected Nixpkgs package or platform")
        status, version, path = row[2:]
        if status == "evaluated":
            if (not isinstance(version, str) or not VERSION.fullmatch(version)
                    or not isinstance(path, str) or not OUTPUT.fullmatch(path)):
                raise ValueError("invalid evaluated package record")
        elif status not in NEGATIVE or version is not None or path is not None:
            raise ValueError("invalid Nixpkgs probe status or fields")
        result[pair] = status, version, path
    return result


def inspect(image, names, system, *, no_nix):
    if not 1 <= len(names) <= MAX_NAMES or len(set(names)) != len(names) or not all(NAME.fullmatch(n) for n in names):
        raise ValueError(f"expected 1 to {MAX_NAMES} distinct top-level package names")
    if system is not None and system not in local_index.TARGETS:
        raise ValueError("unsupported platform")
    targets = (system,) if system else local_index.TARGETS
    revision, signed = local_index.known(image, set(names))
    records = {pair: ("signed", *values) for pair, values in signed.items()}
    needed = [n for n in names if n != "busybox" and any((s, n) not in signed for s in targets)]
    if needed and not no_nix:
        probe = image.nit / "catalog/probe.py"
        raw = sp.check_output([sys.executable, "-B", probe, *needed], timeout=200, stdin=sp.DEVNULL)
        for pair, row in decode(raw, revision, needed).items():
            if pair in signed:
                if row[1:] != signed[pair]:
                    raise ValueError(f"conflicting package records for {pair[0]} {pair[1]}")
            else:
                records[pair] = row
    complete = True
    lines = []
    for name in names:
        for target in targets:
            missing = "bootstrap" if name == "busybox" else "unknown"
            status, version, path = records.get((target, name), (missing, None, None))
            if status not in ("signed", "evaluated"):
                complete = False
            lines.append("\t".join((name, version or "-", target, status, path or "-")))
    return complete, lines


def run(image, names, system, *, no_nix):
    try:
        complete, lines = inspect(image, names, system, no_nix=no_nix)
    except (OSError, ValueError, sp.SubprocessError) as error:
        print(f"nixith-vm resolve: {error}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0 if complete else 1
