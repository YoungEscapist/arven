"""Read the build's five uncompressed newc layers without extracting any paths."""
import hashlib
import mmap
import re
import stat
import tempfile
from pathlib import Path

import image


MAX_PLAN = 16 * 1024 * 1024


def records(data, offset):
    """Yield names as bytes. Never use an archive member name as a host path."""
    while True:
        header = data[offset:offset + 110]
        if len(header) != 110 or not re.fullmatch(b"070701[0-9a-f]{104}", header):
            raise ValueError("invalid generation newc header")
        mode = int(header[14:22], 16)
        size = int(header[54:62], 16)
        length = int(header[94:102], 16)
        if not 2 <= length <= 4096:
            raise ValueError("invalid generation newc name length")
        offset += 110
        name = data[offset:offset + length]
        if (len(name) != length or name[-1] != 0 or b"\0" in name[:-1]
                or any(c in (b"", b".", b"..") for c in name[:-1].split(b"/"))):
            raise ValueError("invalid generation newc name")
        begin = (offset + length + 3) & ~3
        end = begin + size
        offset = (end + 3) & ~3
        if offset > len(data):
            raise ValueError("truncated generation newc record")
        if name == b"TRAILER!!!\0":
            if size or mode:
                raise ValueError("invalid generation newc trailer")
            offset = (offset + 511) & ~511
            if offset > len(data):
                raise ValueError("missing generation newc padding")
            yield None, 0, offset, offset
            return
        yield name[:-1], mode, begin, end


def read_layers(data, hashes, *, private=False, collect=None):
    """Return service plans and /etc digests, optionally collecting specified regular files."""
    offset = 0
    services, etc = {}, {}
    for part in image.parts:
        start = offset
        for name, mode, begin, end in records(data, start):
            if name is None:
                offset = end
                break
            if private and (name == b"etc/nixith/source" or name.startswith(b"etc/nixith/source/")
                            or name == b"lib/nixith/export-drivers"):
                raise ValueError("unexpected source project or export port in the compiled VM")
            if collect is not None and name in collect:
                if collect[name] is not None or not stat.S_ISREG(mode) or not 0 < end - begin <= 1 << 20:
                    raise ValueError("invalid or duplicate collected file")
                collect[name] = data[begin:end]
            if part == "services" and name.startswith(b"etc/nixith/services/"):
                table = services
                name = name.removeprefix(b"etc/nixith/services/")
            elif part == "etc" and name.startswith(b"etc/") and not name.startswith(b"etc/nixith/source/"):
                table = etc
            else:
                continue
            if stat.S_ISDIR(mode):
                continue
            if not stat.S_ISREG(mode) or end - begin > MAX_PLAN:
                raise ValueError("invalid service or configuration file")
            key = name.decode("utf-8")
            if not key.isprintable() or key in table:
                raise ValueError("invalid or duplicate configuration name")
            value = data[begin:end]
            table[key] = value if part == "services" and key == "plan" else hashlib.sha256(value).digest()
        with memoryview(data)[start:offset] as chunk:
            if hashlib.sha256(chunk).hexdigest() != hashes[part]:
                raise ValueError(f"{part} archive does not match the saved generation")
    if offset != len(data):
        raise ValueError("unexpected data after the last generation layer")
    return services, etc


def contents(directory, metadata, *, private=False, collect=None):
    with (directory / "initrd").open("rb") as stream:
        with mmap.mmap(stream.fileno(), length=0, access=mmap.ACCESS_READ) as data:
            return read_layers(data, metadata["objects"], private=private, collect=collect)


def packages(directory):
    if directory is None:
        return {}
    rows = (directory / "nit.lock").read_text().splitlines()[1:]
    result = {}
    for row in rows:
        name, version, path = row.split("\t")
        if name in result or not all(field.isprintable() and field for field in (name, version, path)):
            raise ValueError("invalid or duplicate saved package")
        result[name] = (version, path)
    return result


def package_changes(before, after):
    """Distinguish a rebuild at the same version from an unchanged package."""
    earlier, later = packages(before), packages(after)
    for name in sorted(earlier.keys() | later.keys()):
        old, new = earlier.get(name), later.get(name)
        if old == new:
            continue
        if old and new and old[0] == new[0]:
            yield f"~ {name} {new[0]} (store path changed)"
            continue
        if old:
            yield f"- {name} {old[0]}"
        if new:
            yield f"+ {name} {new[0]}"


def changed(earlier, later):
    for name in sorted(earlier.keys() | later.keys()):
        if earlier.get(name) != later.get(name):
            yield ("+" if name not in earlier else "-" if name not in later else "~") + " " + name


def graph(before, after):
    if "plan" not in before or "plan" not in after:
        raise ValueError("missing ninit plan")
    with tempfile.TemporaryDirectory(prefix="nixith-diff-") as tmp:
        older, newer = Path(tmp) / "old", Path(tmp) / "new"
        older.write_bytes(before["plan"])
        newer.write_bytes(after["plan"])
        difference = image.run(image.nith, "diff", "--compiled", older, newer).splitlines()
        steps = image.run(image.nith, "plan", "--compiled", older, newer).splitlines()
        return difference, steps


def details(old_path, old, new_path, new):
    """Show definitions and predicted service actions, never argv or /etc contents."""
    lines = []
    a, b = old.get("target", "x86_64-linux"), new.get("target", "x86_64-linux")
    if a != b:
        lines.append(f"platform  {a} -> {b}")
    for field in ("hostname", "init", "desktop"):
        a, b = old["system"][field], new["system"][field]
        if a != b:
            lines.append(f"{field}  {a} -> {b}")
    if old["kernel"] != new["kernel"]:
        lines.append(f"Linux  {old['kernel']} -> {new['kernel']}")
    if not any(old["objects"][k] != new["objects"][k] for k in ("services", "etc")):
        return lines
    previous, first = contents(old_path, old)
    current, second = contents(new_path, new)
    changes = list(changed(first, second))
    if changes:
        lines.extend(["Files", *("  " + item for item in changes)])
    if old["system"]["init"] != new["system"]["init"]:
        lines.append("The service manager changes on the next boot")
        return lines
    actions = []
    if old["system"]["init"] == "ninit":
        units, actions = graph(previous, current)
    else:
        units = list(changed(previous, current))
    if units:
        lines.extend(["Service definitions", *("  " + item for item in units)])
    if actions:
        lines.extend(["Service plan (offline)", *("  " + item for item in actions)])
    return lines
