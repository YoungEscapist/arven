#!/usr/bin/env python3
"""Check a copied workstation zipapp and media kit without host tools or saved state."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import zipfile


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            value.update(block)
    return value.hexdigest()


def snapshot(folder):
    return {path.relative_to(folder).as_posix(): digest(path)
            for path in sorted(folder.rglob("*")) if path.is_file() and not path.is_symlink()}


def run(bundle, outside, home, state, *args):
    env = {"HOME": str(home), "XDG_STATE_HOME": str(state),
           "TMPDIR": str(outside), "PATH": str(outside / "empty-path"),
           "LC_ALL": "C.UTF-8"}
    return sp.run([sys.executable, "-I", str(bundle / "run.pyz"), *args],
                  cwd=outside, env=env, stdin=sp.DEVNULL, capture_output=True, timeout=60)


def rejected(bundle, outside, home, state, *args):
    result = run(bundle, outside, home, state, *args)
    require(result.returncode != 0 and b"Traceback" not in result.stderr,
            (args, result.returncode, result.stdout, result.stderr))


def verify(source):
    require((source / "run.pyz").is_file() and (source / "media").is_dir(),
            "expected run.pyz and media/ in the supplied package")
    original = snapshot(source)
    with tempfile.TemporaryDirectory(prefix="workstation portable ", dir="/dev/shm") as temp:
        root = Path(temp)
        bundle = root / "Рабочая станция"
        bundle.mkdir()
        shutil.copyfile(source / "run.pyz", bundle / "run.pyz")
        shutil.copytree(source / "media", bundle / "media", copy_function=shutil.copyfile)
        outside = root / "другой каталог"
        outside.mkdir()
        (outside / "empty-path").mkdir()
        home, state = root / "private home", root / "private state"
        for args in (("--check",), ("--check", "--desktop", "--network", "--tcg")):
            result = run(bundle, outside, home, state, *args)
            require(result.returncode == 0 and b"Traceback" not in result.stderr,
                    (args, result.returncode, result.stdout, result.stderr))
            require(not home.exists() and not state.exists(), "--check created user state")
        rejected(bundle, outside, home, state, "--vm", "portable-absent", "--check")
        rejected(bundle, outside, home, state, "--vm", "../invalid", "--check")
        rejected(bundle, outside, home, state, "--vm", "one", "--vm", "two", "--check")
        rejected(bundle, outside, home, state, "--backup", "no.nx")
        rejected(bundle, outside, home, state, "--vm", "new", "--backup", "no.nx", "--restore-from", "in.nx")
        rejected(bundle, outside, home, state, "--vm", "new", "--backup", "no.nx", "--backup", "no2.nx")
        rejected(bundle, outside, home, state, "--vm", "new", "--restore-from", "missing.nx")
        rejected(bundle, outside, home, state, "--vm", "new", "--restore-from", "missing.nx", "--desktop")
        require(not home.exists() and not state.exists(), "CLI validation created user state")

        media = bundle / "media"
        sums = media / "SHA256SUMS"
        iso = next(path for path in media.iterdir() if path.suffix.lower() == ".iso")
        sums_before = sums.read_bytes()
        sums.write_bytes(sums_before + b" ")
        rejected(bundle, outside, home, state, "--check")
        sums.write_bytes(sums_before)

        extra = media / "unexpected-input"
        extra.write_bytes(b"extra")
        rejected(bundle, outside, home, state, "--check")
        extra.unlink()

        with iso.open("r+b") as stream:
            first = stream.read(1)
            stream.seek(0)
            stream.write(bytes((first[0] ^ 1,)))
            stream.flush()
            os.fsync(stream.fileno())
            try:
                rejected(bundle, outside, home, state, "--check")
            finally:
                stream.seek(0)
                stream.write(first)
                stream.flush()
                os.fsync(stream.fileno())

        saved_iso = root / "saved.iso"
        iso.rename(saved_iso)
        iso.symlink_to(saved_iso)
        rejected(bundle, outside, home, state, "--check")
        iso.unlink()
        saved_iso.rename(iso)

        metadata = media / "BUILD.json"
        metadata_bytes = metadata.read_bytes()
        data = json.loads(metadata_bytes)
        # Metadata still describes the right disc. Even with a recalculated
        # neighboring checksum, the pinned bytes inside run.pyz must win.
        metadata.write_text(json.dumps(data, sort_keys=True) + "\n")
        entries = []
        for line in sums_before.decode("ascii").splitlines():
            _, name = line.split("  ", 1)
            path = media / name
            value = digest(path) if name == "BUILD.json" else line.split("  ", 1)[0]
            entries.append(f"{value}  {name}\n")
        sums.write_text("".join(entries), encoding="ascii")
        rejected(bundle, outside, home, state, "--check")
        metadata.write_bytes(metadata_bytes)
        sums.write_bytes(sums_before)

        program = bundle / "run.pyz"
        original_program = program.read_bytes()
        with zipfile.ZipFile(program) as archive:
            parts = [(item, archive.read(item)) for item in archive.infolist()]
        with zipfile.ZipFile(program, "w") as archive:
            for info, payload in parts:
                if info.filename == "OVMF_VARS.fd":
                    payload = bytes([payload[0] ^ 1]) + payload[1:]
                archive.writestr(info, payload)
        rejected(bundle, outside, home, state, "--check")
        program.write_bytes(original_program)
        result = run(bundle, outside, home, state, "--check")
        require(result.returncode == 0, "could not use restored kit")
        require(not home.exists() and not state.exists(), "rejected inputs created user state")
    require(snapshot(source) == original, "portable input checks changed the supplied package")
    print("PASS copied workstation package, isolated checks, rejected CLI and malformed media, package restored")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    verify(args.directory.resolve())
