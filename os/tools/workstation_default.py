"""Route new Workstation sessions to the current kit without changing saved disks."""
import json
import os

import uefi_runtime as vm
import console_saved as saved
import personal

RELEASES = ("r21", "r20", "r19", "r18")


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


def matches(kit, digest):
    # This bounded selector is only a hint. Launch validates the actual image
    # and disk. A half-built new release must not mask a working older kit.
    try:
        with vm.regular(kit / "BUILD.json") as source:
            manifest = json.loads(source.read(8193))
        return manifest["workstation"]["details"]["esp"]["sha256"] == digest
    except (OSError, ValueError, RecursionError, TypeError, KeyError):
        return False


def edition(build, name, restore_from):
    """Prefer the newest installed default, preserving older named disks."""
    kits = [(f"system-{version}", build / f"next-{version}-7.4" / "kit")
            for version in RELEASES]
    kits.insert(0, ("arven", build / "arven-7.4/kit"))
    available = [(key, kit) for key, kit in kits if os.path.lexists(kit)]
    if not available:
        return None
    if name is not None:
        digest = old_template(build, name, restore_from)
        if digest is not None:
            # Previously selected defaults have priority over a new kit with
            # the same template hash. Explicit --edition always bypasses this.
            legacy = build / "workstation-7.4"
            if legacy.is_dir() and matches(legacy, digest):
                return None
            for key, kit in reversed(available[1:]):
                if matches(kit, digest):
                    return key
    return available[0][0]
