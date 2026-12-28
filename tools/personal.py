"""Copy only the inputs understood by the single-file system client."""
from contextlib import contextmanager
import os
import stat


ETC = ("os-release", "passwd", "group", "motd", "hosts")
MAX = 2 * 1024 * 1024  # system/journal.rs
FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


@contextmanager
def directory(name, parent=None):
    fd = os.open(name, FLAGS | os.O_DIRECTORY, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def copy(parent, name, target, limit=MAX):
    # A FIFO must never block this launcher. Open relative to a pinned parent
    # and inspect the same descriptor that supplies the data.
    with os.fdopen(os.open(name, FLAGS, dir_fd=parent), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError(f"{name}: expected a regular file of at most {limit} bytes")
        data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError(f"{name}: input changed during snapshot")
    with target.open("xb") as dst:
        os.fchmod(dst.fileno(), 0o600)
        dst.write(data)


def snapshot(entry, target):
    """Materialize seven explicit inputs. Never walk or expose a user directory."""
    if entry.suffix != ".nith":
        raise ValueError("the editable system needs a .nith entry")
    target.mkdir(mode=0o700)
    (target / "etc").mkdir(mode=0o700)
    with directory(entry.parent) as root:
        copy(root, entry.name, target / "system.nith")
        copy(root, "catalog.lock", target / "catalog.lock", MAX // 2)
        with directory("etc", root) as etc:
            for name in ETC:
                copy(etc, name, target / "etc" / name)
    return target / "system.nith"
