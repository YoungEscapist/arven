#!/usr/bin/env python3
"""Exercise Source Lab's standalone results import without an emulator."""
import argparse
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch
import zipfile

from boot import Serial  # noqa: F401  add the repository tools like the console tests
from source_builder_inputs import flipped, require, snapshot
import source_console as app

LABELS = {("variant", "off"): "hex", ("variant", "on"): "array",
          ("component", "off"): "include", ("component", "on"): "header"}


def records(raw):
    """Independently read uncompressed newc members, including concatenated initramfs."""
    pos = 0
    while pos < len(raw):
        require(raw[pos:pos + 6] == b"070701", "not a newc record")
        fields = [int(raw[i:i + 8], 16) for i in range(pos + 6, pos + 110, 8)]
        start = pos + 110
        name = raw[start:start + fields[11] - 1].decode("ascii")
        start = (start + fields[11] + 3) & ~3
        end = start + fields[6]
        require(end <= len(raw), "truncated cpio entry")
        if name == "TRAILER!!!":
            pos = (end + 511) & ~511
        else:
            yield name, fields[1], raw[start:end]
            pos = (end + 3) & ~3


def verify_source(archive, rows, locks, key, folder):
    system, kind, choice = key
    actual, supplied = app.results.read(folder, rows, locks)
    require(actual == key, "wrong choice")
    locked = app.results.paths(locks[key], kind, choice)
    target = {"input/" + locked[node][0]: raw for node, raw in supplied.items()}
    protected = {app.results.package(system, node) for node in supplied}
    original = archive.read

    def guard(name, *args, **kwargs):
        require(name not in protected, "used embedded fallback for an external result")
        return original(name, *args, **kwargs)

    with ExitStack() as stack, patch.object(archive, "read", guard):
        fds, _, initrd = app.load(archive, rows, stack, system, kind, supplied)
        seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
        for fd in fds:
            require(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & seals == seals, "unsealed image")
        data = initrd.read_bytes()
        base = archive.getinfo(f"{system}/{kind}.cpio").file_size
        require(not any(name in target for name, _, _ in records(data[:base])), "embedded result in base")
        seen = set()
        for name, mode, body in records(data[base:]):
            require(name not in seen and mode == stat.S_IFREG | 0o444, "duplicate or writable overlay member")
            seen.add(name)
            if name in target:
                require(body == target[name], "wrong injected NAR")
        require(set(target) <= seen, "missing external output")


def exercise(archive_path, fixtures, work):
    env = {"HOME": str(work), "PATH": "", "TMPDIR": str(work),
           "QEMU": "/no-emulator", "QEMU_AARCH64": "/no-emulator"}
    prefix = [sys.executable, "-I", archive_path]

    def invoke(*args, ok=True):
        proc = sp.run([*prefix, *args], env=env, cwd=work, stdin=sp.DEVNULL,
                      capture_output=True, timeout=20)
        if ok:
            require(proc.returncode == 0 and proc.stdout, (args, proc.stderr[:240]))
        else:
            require(proc.returncode != 0 and not proc.stdout and b"Traceback" not in proc.stderr
                    and b"emulator" not in proc.stderr and b"nixith-source:" in proc.stderr,
                    (args, proc.stdout[:100], proc.stderr[:200]))
        return proc.stdout

    with zipfile.ZipFile(archive_path) as archive:
        rows, projects, locks = app.validate(archive)
        for key in locks:
            system, kind, choice = key
            folder = fixtures / system / LABELS[kind, choice]
            verify_source(archive, rows, locks, key, folder)
            loaded = work / "choice.nxsrc"
            loaded.write_bytes(projects[key])
            lock = folder / "build.lock"
            base = ["--results", folder, "--load", loaded, "--require-build-lock", lock]
            require(invoke(*base, "--print-build-lock") == locks[key], "unexpected printed lock")
            invoke(*base, "--check", "--system", system, "--example", kind)
            opposite = "on" if choice == "off" else "off"
            loaded.write_bytes(projects[system, kind, opposite])
            invoke(*base, ok=False)
            loaded.unlink()
            print("PASS", *key, "selected NARs only from supplied directory, sealed guest image", flush=True)

    original = fixtures / app.X86 / "array"
    folder = work / "Готовый результат"
    shutil.copytree(original, folder)
    args = ["--results", folder]
    invoke(*args, "--system", app.arm.TARGET, ok=False)
    invoke(*args, "--example", "component", ok=False)
    invoke(*args, "--require-build-lock", original.parent / "hex/build.lock", ok=False)
    for name in sorted(os.listdir(folder)):
        path = folder / name
        raw = path.read_bytes()
        path.unlink()
        invoke(*args, ok=False)
        path.write_bytes(flipped(raw))
        invoke(*args, ok=False)
        path.unlink()
        path.symlink_to(original / name)
        invoke(*args, ok=False)
        path.unlink()
        os.mkfifo(path)
        invoke(*args, ok=False)
        path.unlink()
        path.write_bytes(raw)
    (folder / "extra").write_bytes(b"")
    invoke(*args, ok=False)
    (folder / "extra").unlink()
    link = work / "directory-link"
    link.symlink_to(folder)
    invoke("--results", link, ok=False)
    link.unlink()
    shutil.rmtree(folder)
    require(not any(work.iterdir()), "unexpected files created")
    print("PASS mismatched selectors, locks, missing, changed, extra, linked and nonregular inputs")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("archive", type=Path)
    cli.add_argument("results", type=Path)
    args = cli.parse_args()
    if not os.getuid() or not os.geteuid():
        cli.error("run as a normal user")
    try:
        root = args.results.resolve(strict=True)
        before = snapshot(root)
        with tempfile.TemporaryDirectory(prefix="lab-inputs-") as temp:
            exercise(args.archive.resolve(strict=True), root, Path(temp))
        require(snapshot(root) == before, "the supplied results changed")
    except (OSError, ValueError, sp.SubprocessError, zipfile.BadZipFile) as error:
        sys.exit(f"source-console-imports: {error}")
