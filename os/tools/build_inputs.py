"""Obtain pinned build inputs through nit. Network access is opt-in."""
import os
from pathlib import Path
import re
import stat
import subprocess as sp

import cache
import image


NIX32 = "0123456789abcdfghijklmnpqrsvwxyz"


def validate_pin(item):
    if (not isinstance(item, dict) or set(item) != {"path", "nar"}
            or not all(isinstance(s, str) for s in item.values())
            or not re.fullmatch(rf"/nix/store/[{NIX32}]{{32}}-[-.a-zA-Z0-9_+]+", item["path"])
            or not re.fullmatch(rf"sha256:[01][{NIX32}]{{51}}", item["nar"])):
        raise ValueError("malformed build input pin")


def locate(filename, dirs, fetch, scratch, *, size=None):
    for directory in dirs:
        path = directory / filename
        if os.path.lexists(path):
            check_file(path, size)
            return path
    if not fetch:
        raise ValueError(f"missing {filename}, use --fetch to obtain missing files")
    dest = scratch / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    sp.run(["curl", "-q", "--fail", "--show-error", "--silent", "--max-time", "180",
            "--max-filesize", str(size or 65536), "--retry", "2", "--output", dest,
            "https://cache.nixos.org/" + filename], check=True, timeout=600)
    check_file(dest, size)
    return dest


def check_file(path, size):
    info = path.lstat()
    valid_size = 0 < info.st_size <= 65536 if size is None else info.st_size == size
    if not stat.S_ISREG(info.st_mode) or not valid_size:
        raise ValueError(f"bad cache input: {path}")


def unpack(key, pin, cli, inputs, fetch, work):
    """Authenticate and stage one pinned object under a private work directory."""
    validate_pin(pin)
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]*", key) or key == "incoming":
        raise ValueError("invalid build input name")
    path = pin["path"]
    filename = Path(path).name.split("-", 1)[0] + ".narinfo"
    downloads = work / "incoming"
    sources = [inputs / "metadata", image.downloaded_metadata(), image.nit / "tests/fixtures/ripgrep"]
    metadata = locate(filename, sources, fetch, downloads)
    auth = ["--path", path, "--metadata", metadata]
    # Derive the archive URL from the local pin. FileSize is a bounded
    # transport hint, distinct from the signed size of the decoded NAR.
    fields = image.run(cli, "cache", "info", *auth).rstrip("\n").split("\t")
    url = f"nar/{pin['nar'][7:]}.nar.zst"
    if (len(fields) != 7 or fields[:2] != [path, pin["nar"]] or fields[3:5] != ["zstd", url]
            or not fields[6].isdigit() or not 1 <= int(fields[6]) <= 256 << 20):
        raise ValueError(f"incorrect authenticated cache record: {key}")
    local = Path(os.environ.get("ARCHIVES", image.nit / "target/archives"))
    archive = locate(url, [inputs, local], fetch, downloads, size=int(fields[6]))
    result = work / key
    sp.run([cli, "cache", "unpack", *auth, "--archive", archive, "--output", result],
           check=True, timeout=180)
    obj = result / "object"
    if not stat.S_ISDIR(obj.lstat().st_mode):
        raise ValueError(f"build input must be a directory: {key}")
    for source, target in ((metadata, inputs / "metadata" / filename), (archive, inputs / url)):
        if source.is_relative_to(downloads):
            cache.private(inputs)
            cache.private(target.parent)
            cache.publish(source, target)
    print(f"Verified {key} ({fields[2]} NAR bytes)", flush=True)
    return obj


def component(tree, name, directory=False):
    """Select a known member by name, never through an absolute store link."""
    path = tree
    if not stat.S_ISDIR(tree.lstat().st_mode):
        raise ValueError("expected a real build input directory")
    if not Path(name).parts or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError(f"invalid build input member: {name}")
    for part in Path(name).parts:
        path = path / part
        mode = path.lstat().st_mode
        if path == tree / name and not directory:
            if not stat.S_ISREG(mode):
                raise ValueError(f"expected regular build input member: {name}")
        elif not stat.S_ISDIR(mode):
            raise ValueError(f"expected real build input directory: {name}")
    return path
