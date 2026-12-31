"""Copy only the inputs understood by the single-file system client."""
import argparse
from contextlib import contextmanager
import ctypes
import fcntl
import os
from pathlib import Path
import secrets
import stat
import subprocess as sp
import tempfile


ETC = ("os-release", "passwd", "group", "motd", "hosts")
MAX = 2 * 1024 * 1024  # system/journal.rs
FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class Once(argparse.Action):
    """Never silently replace an input used to select or activate a personal profile."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"specify {option_string} only once")
        setattr(namespace, self.dest, values)


def publish(stage, output):
    # A concurrent creator may already have reserved an empty directory.
    # Linux RENAME_NOREPLACE refuses even that case, unlike Path.rename.
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                       ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    at_fdcwd, noreplace = -100, 1
    if rename(at_fdcwd, os.fsencode(stage), at_fdcwd, os.fsencode(output), noreplace):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), output)


@contextmanager
def directory(name, parent=None):
    fd = os.open(name, FLAGS | os.O_DIRECTORY, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def read(parent, name, limit=MAX):
    # A FIFO must never block this launcher. Open relative to a pinned parent
    # and inspect the same descriptor that supplies the data.
    with os.fdopen(os.open(name, FLAGS, dir_fd=parent), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError(f"{name}: expected a regular file of at most {limit} bytes")
        data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError(f"{name}: input changed during snapshot")
    return data


def copy(parent, name, target, limit=MAX):
    data = read(parent, name, limit)
    with target.open("xb") as dst:
        os.fchmod(dst.fileno(), 0o600)
        dst.write(data)


def snapshot(entry, target, *, allow_missing_lock=False):
    """Materialize seven explicit inputs. Never walk or expose a user directory."""
    if entry.suffix != ".nith":
        raise ValueError("the editable system needs a .nith entry")
    target.mkdir(mode=0o700)
    (target / "etc").mkdir(mode=0o700)
    with directory(entry.parent) as root:
        copy(root, entry.name, target / "system.nith")
        try:
            copy(root, "catalog.lock", target / "catalog.lock", MAX // 2)
        except FileNotFoundError:
            if not allow_missing_lock:
                raise
        with directory("etc", root) as etc:
            for name in ETC:
                copy(etc, name, target / "etc" / name)
    return target / "system.nith"


def retarget(snapshot, platform, image, local_index, *, no_nix, same_index=False):
    """Update a private snapshot only. The caller validates the result before publishing it."""
    original, names = image.project_requests(snapshot)
    if original == platform:
        return
    check = snapshot.parent.parent / "original"
    check.mkdir()
    image.run(image.nith, "system", snapshot, check / "export")
    image.check_personal(snapshot, check / "export", work=check, target=original, request=(original, names))
    # Keep the byte stream intact. text=True would translate CRLF in comments.
    text = sp.check_output([image.request_cli(), "retarget", snapshot, platform], timeout=30)
    if not 0 < len(text) <= MAX:
        raise ValueError("the retargeted Nith source exceeds the 2 MiB limit")
    snapshot.write_bytes(text)
    if image.project_requests(snapshot) != (platform, names):
        raise ValueError("retarget changed the package list or selected a different platform")
    lock = snapshot.parent / "catalog.lock"
    if same_index:
        # A dual-platform build must never evaluate or re-sign a second
        # catalogue. The owner supplied and verified one index for both.
        trusted = check / "signed/etc/nit"
        files = {name: trusted / name for name in local_index.FILES}
        updated = local_index.lock_for(image.nit_cli, files, names, target=platform)
    else:
        updated = local_index.pins(image, names, lock, target=platform, no_nix=no_nix)
    lock.write_bytes(updated)


def both_platforms(entry, work, image, local_index):
    """Use one snapshot of the caller's seven files and one pinned catalogue."""
    source = snapshot(entry, work / "source")
    origin, _ = image.project_requests(source)
    other, = set(local_index.TARGETS) - {origin}
    converted = snapshot(source, work / "converted")
    retarget(converted, other, image, local_index, no_nix=True, same_index=True)
    inputs = {origin: source, other: converted}
    return {target: inputs[target] for target in local_index.TARGETS}


def latest_lock(fd):
    try:
        return read(fd, "catalog.lock", MAX // 2)
    except FileNotFoundError:
        return None


def verify_snapshot(fd, entry, snapshot_dir, old):
    """Check all seven inputs again, including on an otherwise unchanged run."""
    if (not os.path.samestat(entry.parent.lstat(), os.fstat(fd))
            or read(fd, entry.name) != (snapshot_dir / "system.nith").read_bytes()
            or latest_lock(fd) != old):
        raise ValueError("project changed during the lock update")
    with directory("etc", fd) as etc:
        for name in ETC:
            if read(etc, name) != (snapshot_dir / "etc" / name).read_bytes():
                raise ValueError("etc changed during the lock update")


def replace_lock(fd, entry, snapshot_dir, old, updated):
    """Publish only a checked lock. Refuse concurrent changes to the input."""
    if updated == old:
        verify_snapshot(fd, entry, snapshot_dir, old)
        return
    tmp = ".catalog-" + secrets.token_hex(16)
    out = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
    try:
        with os.fdopen(out, "wb") as stream:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
        verify_snapshot(fd, entry, snapshot_dir, old)
        if old is None:
            # Do not replace a file created between the final check and publication.
            os.link(tmp, "catalog.lock", src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        else:
            os.replace(tmp, "catalog.lock", src_dir_fd=fd, dst_dir_fd=fd)
            tmp = None
        try:
            if tmp is not None:
                leaf, tmp = tmp, None
                os.unlink(leaf, dir_fd=fd)
            os.fsync(fd)
        except OSError as error:
            raise OSError("catalog.lock was published but durability is unconfirmed: "
                          f"{error}. Check nixith-vm packages before retrying") from error
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp, dir_fd=fd)
            except FileNotFoundError:
                pass


def relock(entry, image, local_index, *, no_nix=False):
    """Resolve the package list before loading the new lock and checking the full system."""
    if any(entry.parent.samefile(image.source / template)
           for template in ("configs/console", "configs/arm64")):
        raise ValueError("use a personal project from nixith-vm init")
    with directory(entry.parent) as fd, tempfile.TemporaryDirectory(prefix="nixith-lock-") as tmp:
        owner = os.fstat(fd)
        if owner.st_uid != os.getuid() or owner.st_mode & 0o022:
            raise ValueError("expected an owned project directory without group or public write access")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another project change is running") from None
        work = Path(tmp)
        stage = work / "project"
        source = snapshot(entry, stage, allow_missing_lock=True)
        platform, requested = image.project_requests(source)
        lock = stage / "catalog.lock"
        old = lock.read_bytes() if lock.exists() else None
        if old is not None:
            local_index.lock_id(lock)
        updated = local_index.pins(image, requested, lock if old is not None else None,
                                   target=platform, no_nix=no_nix)
        lock.write_bytes(updated)
        export = work / "export"
        image.run(image.nith, "system", source, export)
        image.check_personal(source, export, work=work, target=platform, request=(platform, requested))
        replace_lock(fd, entry, stage, old, updated)
        print("Unchanged" if updated == old else "Updated", entry.parent / "catalog.lock")
