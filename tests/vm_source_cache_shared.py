#!/usr/bin/env python3
"""Have two real Source Lab processes request the same verified cache entry."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import os
from pathlib import Path
import select
import sys
import tempfile
from unittest.mock import patch
import zipfile

from boot import Serial  # noqa: F401
import source_console as app
import vm_source_try as vm
from vm_source_cache import directory, snapshot
from vm_universal import require


def exercise(archive, fixtures, temp, tcg):
    fixture = fixtures / app.X86 / "header"
    lock = (fixture / "build.lock").read_bytes()
    key = app.X86, "component", "on"
    with zipfile.ZipFile(archive) as source:
        _, projects, locks = app.validate(source)
    require(locks[key] == lock, "fixture does not match the reviewed choice")
    cache, early, late = (temp / name for name in ("cache", "first", "second"))
    for dest in (cache, early, late):
        dest.mkdir(mode=0o700)
    request, project = late / "request.nith", early / "project.nxsrc"
    request.write_bytes((fixture / "options.nith").read_bytes())
    project.write_bytes(projects[key])
    tools = vm.environment
    names = tuple(app.results.NAMES[n] for n in app.results.NODES[key[1:]])

    def run(folder, selection):
        command = [sys.executable, "-I", archive, "--try", selection, "--cache", cache,
                   "--require-build-lock", fixture / "build.lock", "--reuse-from", fixture]
        if tcg:
            command.append("--tcg")
        return vm.session(command, folder, app.X86, "header", lock, names, set(names), True)

    # Pause the Nith compiler launch after the first snapshot of the empty
    # directory. The independent .nxsrc session needs no compiler and can
    # publish a winner. Neither the builder nor the client is patched.
    ready, proceed = temp / "ready", temp / "proceed"

    def environment(folder, system):
        env = tools(folder, system)
        if folder == late:
            gate = temp / "compiler"
            gate.write_text(f"""#!{sys.executable} -I
import os, select, sys
if any("nixith.options-test=1" in option for option in sys.argv):
    reader = os.open({str(proceed)!r}, os.O_RDONLY | os.O_NONBLOCK)
    writer = os.open({str(ready)!r}, os.O_WRONLY | os.O_NONBLOCK)
    os.write(writer, b"1")
    if not select.select([reader], [], [], 75)[0] or os.read(reader, 1) != b"1":
        sys.exit("compiler gate timed out")
    os.close(reader)
    os.close(writer)
os.execv({env["QEMU"]!r}, [{env["QEMU"]!r}, *sys.argv[1:]])
""")
            gate.chmod(0o500)
            env["QEMU"] = str(gate)
        return env

    with ExitStack() as stack:
        def channel(path):
            os.mkfifo(path, mode=0o600)
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
            stack.callback(os.close, fd)
            return fd
        reader, writer = channel(ready), channel(proceed)
        stack.enter_context(patch.object(vm, "environment", environment))
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        delayed = pool.submit(run, late, request)
        try:
            require(select.select([reader], [], [], 20)[0] and os.read(reader, 1) == b"1", "no compiler gate")
            require(not list(cache.iterdir()), "a build started before the request was checked")
            first = run(early, project)
            require(b"Cached verified results." in first, "first session did not publish")
            saved = snapshot(cache)
        finally:
            os.write(writer, b"1")
        second = delayed.result(timeout=240)
        require(b"Verified results already cached." in second, "second session did not see the winner")
    require(snapshot(cache) == saved, "delayed session modified a cached file")
    require(directory(cache / app.source_cache.label(key)) == directory(fixture), "unexpected cached outputs")
    print("PASS two Source Lab clients, one shared result, unchanged files and two independent rollbacks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--tcg", action="store_true")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="concurrent-cache-") as directory_name:
        exercise(args.archive.resolve(strict=True), args.results.resolve(strict=True), Path(directory_name), args.tcg)
