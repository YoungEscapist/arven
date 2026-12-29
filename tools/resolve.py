"""Inspect exact package choices without creating a project, issuing keys or fetching."""
import json
import os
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


def cache_status(image, paths):
    # Different attributes can be aliases of the same store output.
    unique = list(dict.fromkeys(paths))
    if not unique:
        return {}
    args = [image.nit_cli, "cache-status"]
    for folder in image.metadata_sources():
        args.extend(("--metadata", folder))
    archives = os.environ.get("ARCHIVES", image.nit / "target/archives")
    result = sp.run([*args, "--archives", archives, *unique], stdout=sp.PIPE, stdin=sp.DEVNULL, timeout=300)
    if result.returncode not in (0, 1):
        raise ValueError("nit could not verify the local cache")
    fields = result.stdout.decode("ascii").splitlines()
    if len(fields) != len(unique):
        raise ValueError("unexpected number of cache results")
    checks = {}
    for path, line in zip(unique, fields, strict=True):
        row = line.split("\t")
        if len(row) != 4 or row[0] != path:
            raise ValueError("unexpected cache result")
        status, count, size = row[1:]
        if status == "missing-metadata":
            if (count, size) != ("-", "-"):
                raise ValueError("partial cache totals")
        elif (status not in ("verified", "missing-archive")
              or not re.fullmatch(r"[1-9][0-9]{0,3}", count) or int(count) > 4096
              or not re.fullmatch(r"[1-9][0-9]{0,9}", size) or int(size) > 1 << 30 or int(size) % 8):
            raise ValueError("invalid cache status or totals")
        checks[path] = status, count, size
    if (result.returncode == 0) != all(row[0] == "verified" for row in checks.values()):
        raise ValueError("inconsistent cache verification")
    return checks


def details(image, names, system, *, no_nix, cache=False, personal=False):
    """Authenticate one catalogue view, then batch probes within each tool's limits."""
    limit = 128 if personal else MAX_NAMES
    if not 1 <= len(names) <= limit or len(set(names)) != len(names) or not all(NAME.fullmatch(n) for n in names):
        raise ValueError(f"expected 1 to {limit} distinct top-level package names")
    if system is not None and system not in local_index.TARGETS:
        raise ValueError("unsupported platform")
    targets = (system,) if system else local_index.TARGETS
    revision, signed = local_index.known(image, set(names))
    records = {pair: ("signed", *values) for pair, values in signed.items()}
    needed = [n for n in names if n != "busybox" and any((s, n) not in signed for s in targets)]
    if no_nix:
        needed = []
    for start in range(0, len(needed), MAX_NAMES):
        probe = image.nit / "catalog/probe.py"
        batch = needed[start:start + MAX_NAMES]
        raw = sp.check_output([sys.executable, "-B", probe, *batch], timeout=200, stdin=sp.DEVNULL)
        for pair, row in decode(raw, revision, batch).items():
            if pair in signed:
                if row[1:] != signed[pair]:
                    raise ValueError(f"conflicting package records for {pair[0]} {pair[1]}")
            else:
                records[pair] = row
    checks = {}
    if cache:
        paths = list(dict.fromkeys(row[2] for (platform, _), row in records.items()
                                   if platform in targets and row[2]))
        size = MAX_NAMES * len(local_index.TARGETS)
        for start in range(0, len(paths), size):
            checks.update(cache_status(image, paths[start:start + size]))
    complete = True
    lines = []
    for name in names:
        for target in targets:
            missing = "bootstrap" if name == "busybox" else "unknown"
            status, version, path = records.get((target, name), (missing, None, None))
            if status not in ("signed", "evaluated"):
                complete = False
            row = (name, version or "-", target, status, path or "-")
            if cache:
                state = checks[path] if path else ("-", "-", "-")
                complete &= state[0] == "verified"
                row += state
            lines.append(row)
    return complete, lines


def inspect(image, names, system, *, no_nix, cache=False):
    complete, rows = details(image, names, system, no_nix=no_nix, cache=cache)
    return complete, ["\t".join(row) for row in rows]


def run(image, names, system, *, no_nix, cache=False):
    try:
        complete, lines = inspect(image, names, system, no_nix=no_nix, cache=cache)
    except (OSError, ValueError, sp.SubprocessError) as error:
        print(f"nixith-vm resolve: {error}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0 if complete else 1
