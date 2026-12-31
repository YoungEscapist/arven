"""Inspect package choices. Only --estimate may read missing metadata from the network."""
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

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


def metadata_args(image, extra=None):
    args = []
    for folder in image.metadata_sources():
        args.extend(("--metadata", folder))
    if extra is not None:
        args.extend(("--metadata", extra))
    return args


def query_cache(image, unique, *, total=False, extra=None):
    args = [image.nit_cli, "cache-status"]
    if total:
        args.append("--total")
    args.extend(metadata_args(image, extra))
    archives = os.environ.get("ARCHIVES", image.nit / "target/archives")
    result = sp.run([*args, "--archives", archives, *unique], stdout=sp.PIPE, stdin=sp.DEVNULL, timeout=300)
    if result.returncode not in (0, 1):
        raise ValueError("nit could not verify the local cache")
    return result


def cache_status(image, paths):
    # Different attributes can be aliases of the same store output.
    unique = list(dict.fromkeys(paths))
    if not unique:
        return {}
    result = query_cache(image, unique)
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


def cache_total(image, paths, *, extra=None):
    """Report one closure per platform, never add per-root sizes."""
    unique = list(dict.fromkeys(paths))
    if not 1 <= len(unique) <= 128:
        raise ValueError("expected 1 to 128 distinct store paths for a cache total")
    result = query_cache(image, unique, total=True, extra=extra)
    raw = result.stdout.decode("ascii")
    fields = raw.removesuffix("\n").split("\t")
    if len(fields) != 8 or fields[0] != "total" or not raw.endswith("\n"):
        raise ValueError("unexpected combined cache result")
    status, *values = fields[1:]
    if status == "missing-metadata":
        if values != ["-"] * 6 or result.returncode != 1:
            raise ValueError("unexpected partial cache size")
    else:
        if not all(re.fullmatch(r"0|[1-9][0-9]{0,11}", val) for val in values):
            raise ValueError("invalid combined cache size")
        count, nar, files, size, missing, needed = map(int, values)
        # Match nit's limits before forwarding its response to scripts.
        if (not len(unique) <= count <= 4096 or not 8 * count <= nar <= 1 << 30 or nar % 8
                or not 1 <= files <= count or not 0 <= missing <= files
                or not missing <= needed <= missing * (128 << 20)
                or not files - missing <= size - needed <= (files - missing) * (128 << 20)
                or status != ("missing-archive" if missing else "verified")
                or result.returncode != int(missing != 0)):
            raise ValueError("inconsistent combined cache result")
    return fields[1:]


def estimate_total(image, paths):
    # No key or catalogue is issued. Follow only signed narinfo references,
    # leaving existing directories read-only, even for an explicit METADATA.
    if __package__:
        from . import cache
    else:
        import cache
    roots = list(dict.fromkeys(paths))
    with tempfile.TemporaryDirectory(prefix="nit-estimate-") as work:
        extra = Path(work)
        args = [image.nit_cli, "cache-status", "--needed", *metadata_args(image, extra), *roots]
        cache.download_metadata(extra, lambda: image.run(*args))
        result = cache_total(image, roots, extra=extra)
        if result[0] == "missing-metadata":
            raise ValueError("metadata changed while estimating the package selection")
        return result


def totals(image, names, system, *, no_nix, personal=False, estimate=False):
    complete, rows = details(image, names, system, no_nix=no_nix, personal=personal)
    result = ["SYSTEM\tPROGRAMS\tCACHE\tPATHS\tNAR_BYTES\tARCHIVES\tARCHIVE_BYTES\tMISSING_ARCHIVES\tMISSING_BYTES\tUNRESOLVED"]
    for target in ((system,) if system else local_index.TARGETS):
        selected = [(name, path) for name, _, platform, _, path in rows if platform == target]
        missing = [name for name, path in selected if path == "-"]
        paths = [path for _, path in selected if path != "-"]
        # Still check the available inputs. An unknown name must never hide
        # corruption elsewhere in the same request.
        check = estimate_total if estimate and not missing else cache_total
        row = check(image, paths) if paths else None
        if missing:
            row = ["unresolved", *(["-"] * 6)]
        complete &= row[0] == "verified"
        result.append("\t".join((target, str(len(selected)), *row, ",".join(missing) or "-")))
    return complete, result


def inspect(image, names, system, *, no_nix, cache=False):
    complete, rows = details(image, names, system, no_nix=no_nix, cache=cache)
    return complete, ["\t".join(row) for row in rows]


def run(image, names, system, *, no_nix, cache=False, total=False, estimate=False):
    try:
        if total or estimate:
            complete, lines = totals(image, names, system, no_nix=no_nix, estimate=estimate)
        else:
            complete, lines = inspect(image, names, system, no_nix=no_nix, cache=cache)
    except (OSError, ValueError, sp.SubprocessError) as error:
        print(f"nixith-vm resolve: {error}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0 if complete else 1
