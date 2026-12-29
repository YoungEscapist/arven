"""Package a saved generation without evaluating Nith, using a cache or booting a guest."""
from contextlib import ExitStack
import os
from pathlib import Path
import stat
import tempfile
import zipfile
import zlib

import arm64_runtime
import home_store
import image
from make_demo import write
import personal
import saved_guest
import vm_diff
import vm_store


PROGRAMS = {"__main__.py": "saved_guest.py", "portable.py": "portable.py",
            "vm_runtime.py": "vm_runtime.py"}
PAYLOAD = ("generation.json", "nit.lock", "bzImage", "initrd")


def encode(directory, digest, file):
    tools = Path(__file__).resolve().parent
    with file.open("xb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(stream, "w") as archive:
            archive.comment = saved_guest.PREFIX + digest.encode("ascii")
            for name, script in PROGRAMS.items():
                write(archive, name, tools / script)
            for name in PAYLOAD:
                source = directory / name
                if not 0 < source.lstat().st_size <= saved_guest.LIMITS[name]:
                    raise ValueError(f"unsupported portable VM file size: {name}")
                write(archive, name, source)
        stream.flush()
        os.fchmod(stream.fileno(), 0o700)
        os.fsync(stream.fileno())


def outside_history(pinned, state):
    if pinned.resolve(strict=True).is_relative_to(state.resolve(strict=False)):
        raise ValueError("choose a filename outside the VM history")
    # Home history is an exact set of numbered files. Even an unrelated
    # archive would invalidate it. Check again on the pinned parent at publish.
    marker = pinned / "format"
    try:
        info = marker.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISREG(info.st_mode) and info.st_size == len(home_store.FORMAT):
        with os.fdopen(os.open(marker, personal.FLAGS), "rb") as stream:
            if stream.read(len(home_store.FORMAT) + 1) == home_store.FORMAT:
                raise ValueError("choose a filename outside the home store")


def destination(state, output):
    output = Path(os.path.abspath(output))
    vm_store.check_source(str(output))
    if os.path.lexists(output):
        raise ValueError(f"choose a new archive filename: {output}")
    outside_history(output.parent, state)
    if output.resolve(strict=False) == state.resolve(strict=False):
        raise ValueError("choose a filename outside the VM history")
    return output


def archive(state, output, writer):
    """Use a pinned parent and publish only a completely verified archive."""
    with personal.directory(output.parent) as parent:
        pinned = Path(f"/proc/self/fd/{parent}")
        outside_history(pinned, state)
        with tempfile.TemporaryDirectory(dir=pinned) as temp:
            candidate = Path(temp) / "generation.pyz"
            try:
                writer(candidate)
            except (zipfile.BadZipFile, zlib.error, EOFError) as error:
                raise ValueError("could not read back the packed VM") from error
            checksum = image.sha(candidate)
            if not os.path.samestat(output.parent.lstat(), os.fstat(parent)):
                raise ValueError("output parent changed during packing")
            outside_history(pinned, state)
            image.publish(candidate, pinned / output.name)
            try:
                os.fsync(parent)
            except OSError as error:
                raise OSError(f"{output} was published but durability is unconfirmed: {error}") from error
    return checksum


def publish(state, history, number, output):
    selected = number if number is not None else history["selected"]
    digest = vm_store.entry(history, selected)["digest"]
    output = destination(state, output)
    # Read the selected immutable directory, never the source path in state.json.
    generation, info = vm_store.generation(state, history, selected)
    vm_diff.contents(generation, info)
    tools = Path(__file__).resolve().parent
    arm = info["format"] == arm64_runtime.SAVED
    if not arm:
        programs = {name: (tools / file).read_bytes() for name, file in PROGRAMS.items()}

    def pack(candidate):
        if arm:
            import make_arm64_demo
            make_arm64_demo.pack(generation, candidate, saved_digest=digest)
        else:
            encode(generation, digest, candidate)
            with ExitStack() as stack:
                saved_guest.load(candidate, stack, expected=digest, programs=programs)

    checksum = archive(state, output, pack)
    print(f"Generation {selected}  {digest}")
    print(f"{checksum}  {output}")
