"""Join a Source Kit result to a pinned Source Lab choice without running host tools."""
import hashlib
import os
import re
import stat

import personal


NAMES = {"xxd": "xxd-include.nar", "header": "xxd-header.nar",
         "hex": "xxd-render.nar", "c": "xxd-render-c.nar"}
NODES = {("component", "off"): ("xxd",), ("component", "on"): ("xxd", "header"),
         ("variant", "off"): ("hex",), ("variant", "on"): ("xxd", "c")}
CONTROLS = ("options.nith", "outputs.tsv")
MAX = 65536
DIGEST = r"[01][0-9abcdfghijklmnpqrsvwxyz]{51}"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def paths(lock, example, choice):
    """Use only the lab's own lock for destination names. Never parse caller TSV paths."""
    result = {}
    for row in lock.decode("ascii").splitlines():
        if not row.startswith("node\t"):
            continue
        _, node, _, digest, size = row.split("\t")
        if node == "tool":
            continue
        require(node in NAMES and node not in result and re.fullmatch("sha256:" + DIGEST, digest)
                and re.fullmatch("[1-9][0-9]{0,4}", size) and int(size) <= MAX,
                "invalid result in the embedded build lock")
        result[node] = (digest[7:] + ".nar", int(size))
    require(tuple(result) == NODES[example, choice], "unexpected outputs in the embedded build lock")
    return result


def verified(data, rows, key):
    require(hashlib.sha256(data).hexdigest() == rows[key], "checksum mismatch for " + key)
    return data


def package(platform, node):
    return f"{platform}/packages/{NAMES[node]}"


def read(folder, rows, locks):
    """Read each member once, relative to a pinned directory, before opening any output."""
    with personal.directory(folder) as fd:
        return read_open(fd, rows, locks)


def read_open(fd, rows, locks):
    lock = personal.read(fd, "build.lock", 256 << 10)
    matches = [key for key, value in locks.items() if value == lock]
    require(len(matches) == 1, "unknown Source Lab build lock")
    platform, example, choice = key = matches[0]
    nodes = paths(locks[key], example, choice)
    expected = {"build.lock", *CONTROLS, *(NAMES[n] for n in nodes)}
    require(set(os.listdir(fd)) == expected, "incomplete result directory or unexpected files")
    for name in CONTROLS:
        verified(personal.read(fd, name, MAX), rows, f"{platform}/{example}/{choice}.{name}")
    outputs = {}
    for node, (_, size) in nodes.items():
        raw = personal.read(fd, NAMES[node], size)
        require(len(raw) == size, "truncated " + NAMES[node])
        outputs[node] = verified(raw, rows, package(platform, node))
    return key, outputs


def resolve(archive, rows, platform, example, supplied):
    """The base cpio has no package slots populated. Each NAR has a single source."""
    entries, selected = {}, set()
    for choice in ("off", "on"):
        name = f"{platform}/{example}/{choice}.lock"
        lock = verified(archive.read(name), rows, name)
        for node, record in paths(lock, example, choice).items():
            require(node not in entries or entries[node] == record, "conflicting package references")
            entries[node] = record
    result = {}
    for node, (name, size) in entries.items():
        key = package(platform, node)
        if node in supplied:
            data = supplied[node]
            selected.add(node)
        else:
            data = archive.read(key)
        require(len(data) == size and name not in result, "invalid or overlapping archive member")
        result[name] = verified(data, rows, key)
    require(selected == supplied.keys(), "unused or incompatible result")
    return result


def overlay(stream, files):
    """Append one uncompressed newc containing only regular records in /input."""
    def put(number, path, mode, raw):
        encoded = path.encode("ascii") + b"\0"
        values = (number, mode, 0, 0, 1, 0, len(raw), 0, 0, 0, 0, len(encoded), 0)
        stream.write(b"070701" + b"".join(b"%08x" % value for value in values) + encoded)
        stream.write(bytes(-stream.tell() % 4))
        stream.write(raw)
        stream.write(bytes(-stream.tell() % 4))

    require(stream.tell() % 512 == 0, "missing initramfs padding")
    for number, (name, data) in enumerate(sorted(files.items()), 1):
        require(re.fullmatch(DIGEST + r"\.nar", name) and 0 < len(data) <= MAX,
                "invalid NAR overlay entry")
        put(number, "input/" + name, stat.S_IFREG | 0o444, data)
    put(0, "TRAILER!!!", 0, b"")
    stream.write(bytes(-stream.tell() % 512))
