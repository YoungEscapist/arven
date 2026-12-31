"""Atomic, user-owned history of immutable, diskless VM generations on Linux."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

import arm64_runtime
import image


VERSION = "nixith-vm-1"
LIMIT = 1024 * 1024


def empty():
    return dict(format=VERSION, selected=None, previous=None, entries=[])


def check_source(path):
    if (not isinstance(path, str) or not path.startswith("/") or len(os.fsencode(path)) > 4096
            or not path.isprintable()):
        raise ValueError("expected an absolute, printable source path")
    return path


def entry(history, number=None):
    if number is None:
        number = history["selected"]
    if number is None:
        raise ValueError("no selected VM generation, use nixith-vm apply first")
    if type(number) is not int or not 1 <= number <= len(history["entries"]):
        raise ValueError("unknown generation number")
    return history["entries"][number - 1]


def validate(history):
    if (not isinstance(history, dict) or set(history) != set(empty())
            or history["format"] != VERSION or not isinstance(history["entries"], list)
            or not history["entries"]):
        raise ValueError("invalid VM state")
    entry(history)
    previous = history["previous"]
    if previous is not None:
        entry(history, previous)
        if previous == history["selected"]:
            raise ValueError("invalid previous generation")
    for item in history["entries"]:
        if (not isinstance(item, dict) or set(item) != {"source", "digest"}
                or not isinstance(item["digest"], str)
                or not re.fullmatch("[0-9a-f]{64}", item["digest"])):
            raise ValueError("invalid VM generation record")
        check_source(item["source"])


def encoded(history):
    validate(history)
    data = json.dumps(history, sort_keys=True, indent=2).encode("ascii") + b"\n"
    if len(data) > LIMIT:
        raise ValueError("VM history exceeds one MiB")
    return data


def private(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f"expected a private, user-owned VM state directory: {path}")


def load(path):
    if not os.path.lexists(path):
        return empty()
    private(path)
    index = path / "state.json"
    try:
        info = index.lstat()
    except FileNotFoundError:
        raise ValueError(f"unrecognised directory, choose a new --state path: {path}") from None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
            or info.st_size > LIMIT):
        raise ValueError("expected a private, regular VM state file")
    data = index.read_bytes()
    history = json.loads(data)
    if not isinstance(history, dict):
        raise ValueError("invalid VM history")
    checksum = history.pop("sha256", None)
    if checksum != hashlib.sha256(encoded(history)).hexdigest():
        raise ValueError("VM history checksum mismatch")
    return history


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def commit(path, history):
    """Persist all image bytes before publishing the one mutable pointer."""
    checksum = hashlib.sha256(encoded(history)).hexdigest()
    data = json.dumps({**history, "sha256": checksum}, sort_keys=True, indent=2) + "\n"
    if len(data) > LIMIT:
        raise ValueError("VM history exceeds one MiB")
    with tempfile.TemporaryDirectory(dir=path) as work:
        new = Path(work) / "state.json"
        with new.open("x", encoding="ascii") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(new, path / "state.json")
    sync(path)


@contextmanager
def transaction(path):
    """Serialize writers. A first, unsuccessful apply leaves no state directory."""
    if not os.path.lexists(path):
        with tempfile.TemporaryDirectory(dir=path.parent) as work:
            fresh = Path(work) / "state"
            fresh.mkdir(mode=0o700)
            yield fresh, empty()
            load(fresh)
            image.publish(fresh, path)
            sync(path.parent)
        return
    private(path)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another process is updating this VM") from None
        yield path, load(path)
    finally:
        os.close(fd)


def verified(directory, digest):
    if os.path.lexists(directory / "Image"):
        if os.path.lexists(directory / "bzImage"):
            raise ValueError("ambiguous VM kernel")
        info = arm64_runtime.validate(directory, saved=True)
    else:
        info = image.validate(directory)
    if image.sha(directory / "generation.json") != digest:
        raise ValueError("saved generation manifest changed")
    return info


def generation(path, history, number=None):
    digest = entry(history, number)["digest"]
    directory = path / digest
    return directory, verified(directory, digest)


def save(path, staged, digest):
    """Recover a completed, unselected directory after an interrupted switch."""
    destination = path / digest
    if not os.path.lexists(destination):
        info = verified(staged, digest)
        kernel = "Image" if info["format"] == arm64_runtime.SAVED else "bzImage"
        for name in ("generation.json", "nit.lock", kernel, "initrd"):
            file = staged / name
            file.chmod(0o444)
            sync(file)
        sync(staged)
        image.publish(staged, destination)
        sync(path)
    verified(destination, digest)
    return destination


def select(path, history, number):
    entry(history, number)
    if number != history["selected"]:
        commit(path, {**history, "previous": history["selected"], "selected": number})
