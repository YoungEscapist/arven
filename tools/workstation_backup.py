"""Offline, non-replacing transfers of closed Workstation snapshots."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import tempfile

import console_runtime as console
import console_saved as saved
import personal
import workstation_saved as encrypted


class Reader:
    """Hash exactly the serialized bytes consumed by the bounded disk decoder."""
    def __init__(self, stream):
        self.stream = stream
        self.sha = hashlib.sha256()

    def read(self, size):
        block = self.stream.read(size)
        self.sha.update(block)
        return block


def location(parent, name):
    return saved.identity(os.stat(name, dir_fd=parent, follow_symlinks=False))


def transfer(state, name, template, *, backup, restore_from):
    """Check all input before creating state. Publish a new file or a complete VM directory."""
    saved.name_check(name)
    if (backup is None) == (restore_from is None):
        raise ValueError("choose --backup or --restore-from")
    path = Path(backup if backup is not None else restore_from)
    if path.suffix != ".nx" or path.name == saved.SNAPSHOT:
        raise ValueError("use a separate .nx backup file, not disk.nx")
    with ExitStack() as stack:
        outside = stack.enter_context(personal.directory(path.parent))
        info = os.fstat(outside)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("choose a personal directory for the backup")
        if backup is not None:
            # The normal session holds the same exclusive lock until after off.
            src = stack.enter_context(saved.directory(state(False), name, create=False))
            leaf = saved.SNAPSHOT
        else:
            src, leaf = outside, path.name
        original = location(src, leaf)
        fd = os.open(leaf, saved.FLAGS, dir_fd=src)
        source = stack.enter_context(os.fdopen(fd, "rb"))

        def stable():
            if saved.identity(os.fstat(fd)) != original or location(src, leaf) != original:
                raise ValueError("snapshot changed during transfer")

        stable()
        checked = Reader(source)
        with ExitStack() as memory:
            disk = console.new_disk(memory)
            saved.read_disk(checked, disk, template["sha256"])
            encrypted.clean(disk, template)
        stable()
        if backup is not None:
            dest, target = outside, path.name
        else:
            root = stack.enter_context(personal.directory(state(True)))
            dest = saved.private_dir(stack, root, "console-vms", True)
            target = name

        # Use the pinned directory throughout, including for renameat2(NOREPLACE).
        parent = Path("/proc/self/fd") / str(dest)
        if os.path.lexists(parent / target):
            raise ValueError(f"destination already exists: {target}")
        with tempfile.TemporaryDirectory(dir=parent, prefix=".transfer-") as tmp:
            stage = Path(tmp) / "new"
            if restore_from is not None:
                stage.mkdir(mode=0o700)
                new = stage / saved.SNAPSHOT
            else:
                new = stage
            source.seek(0)
            with new.open("x+b") as output:
                os.fchmod(output.fileno(), 0o600)
                remaining = original[3]
                while remaining:
                    data = saved.read_exact(source, min(remaining, saved.BLOCK))
                    output.write(data)
                    remaining -= len(data)
                output.flush()
                os.fsync(output.fileno())
                output.seek(0)
                if hashlib.file_digest(output, "sha256").digest() != checked.sha.digest():
                    raise ValueError("snapshot changed while copying")
            if restore_from is not None:
                with personal.directory(stage) as inner:
                    os.fsync(inner)
            stable()
            personal.publish(stage, parent / target)
            os.fsync(dest)
    action = f"Создана копия {path}" if backup is not None else f"Восстановлена ВМ {name}"
    print(f"{action} ({original[3]} байт). SHA-256 {checked.sha.hexdigest()}")
    return 0
