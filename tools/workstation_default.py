"""Route new Workstation sessions to the current kit without changing saved disks."""
import json
import os

import uefi_runtime as vm
import console_saved as saved
import personal

CURRENT = "system-r18"


def header(directory, name):
    """Read only the fixed template selector. Restore verifies the full snapshot."""
    with os.fdopen(os.open(name, saved.FLAGS, dir_fd=directory), "rb") as stream:
        saved.identity(os.fstat(stream.fileno()))
        if saved.read_exact(stream, len(saved.MAGIC)) != saved.MAGIC:
            raise ValueError("invalid VM snapshot")
        return saved.read_exact(stream, 32).hex()


def old_template(build, name, restore_from):
    saved.name_check(name)
    if restore_from is not None:
        if restore_from.suffix != ".nx" or restore_from.name == saved.SNAPSHOT:
            raise ValueError("choose a separate .nx backup")
        with personal.directory(restore_from.parent) as source:
            return header(source, restore_from.name)
    try:
        with saved.directory(build / "workstation", name, create=False) as folder:
            return header(folder, saved.SNAPSHOT)
    except FileNotFoundError:
        return None


def edition(build, name, restore_from):
    """Only choose between the two known defaults. An explicit kit always wins."""
    current = build / "next-r18-7.4" / "kit"
    if not os.path.lexists(current):
        return None
    legacy = build / "workstation-7.4"
    if name is not None and legacy.is_dir():
        digest = old_template(build, name, restore_from)
        if digest is not None:
            # Read a bounded selector, not either ISO. This also lets an old
            # VM run if the new kit is still being built. Both launch paths
            # validate the selected ISO and the whole disk independently.
            try:
                with vm.regular(legacy / "BUILD.json") as source:
                    manifest = json.loads(source.read(8193))
                previous = manifest["workstation"]["details"]["esp"]["sha256"]
            except (OSError, ValueError, RecursionError, TypeError, KeyError):
                previous = None
            if previous == digest:
                return None
    return CURRENT
