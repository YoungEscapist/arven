#!/usr/bin/env python3
"""Stage and verify the exact, offline terminal alpha for local testing."""
import argparse
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import zipfile

from personal import publish


ROOT = Path(__file__).resolve().parents[1]
PROGRAM = "nixith-installer-tty-7.4.pyz"
DOCUMENT = ROOT / "docs/console-alpha.ru.md"
MEMBERS = (PROGRAM, "README.ru.md", "BUILD.json")
CHECKSUMS = "SHA256SUMS"
SIZE = 90437827
SHA = "93f1dee7b95f6228fa9e400ad2444370481fd9a92cf4569cba09e9cb223baec1"
FICLONE = 0x40049409  # Linux, clone into the destination file without sharing its inode
SOURCES = {
    "nixith-next": "152ab6c02ad94b3e854627475c0681e99d18d7e3",
    "ninit-next": "9ca804c442e13a9feac4cfb10317be25c740adc3",
    "nit-next": "83811cbb23f69cb99ae745520bf0b34a86434ba4",
}


def regular(path, size=None):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022
            or info.st_nlink != 1 or (size is not None and info.st_size != size)):
        raise ValueError(f"expected a private, regular file of the correct size: {path.name}")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    stream = os.fdopen(fd, "rb")
    if not os.path.samestat(info, os.fstat(fd)):
        stream.close()
        raise ValueError(f"changed input: {path.name}")
    return stream


def duplicate(source, target, size=SIZE):
    with regular(source, size) as src, target.open("xb") as dest:
        try:
            fcntl.ioctl(dest.fileno(), FICLONE, src.fileno())
        except OSError as error:
            if error.errno not in (errno.ENOTTY, errno.EXDEV, errno.EINVAL, errno.EOPNOTSUPP, errno.ENOSYS):
                raise
            shutil.copyfileobj(src, dest, length=1 << 20)
        dest.flush()
        os.fsync(dest.fileno())


def metadata(program):
    # The outer digest is fixed independently of the archive and its own checksums.
    with regular(program, SIZE) as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SHA:
            raise ValueError("the installer does not match the reviewed terminal alpha")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            image = json.loads(archive.read("manifest.json"))
    return (json.dumps(dict(edition="console-alpha", installer=PROGRAM, sha256=SHA,
                            repositories=SOURCES, image=image), indent=2, sort_keys=True) + "\n").encode()


def content(folder):
    guide = DOCUMENT.read_bytes()
    if SHA.encode() not in guide or PROGRAM.encode() not in guide:
        raise ValueError("guide and reviewed launcher differ")
    return {"README.ru.md": guide, "BUILD.json": metadata(folder / PROGRAM)}


def sums(text):
    values = {name: hashlib.sha256(data).hexdigest() for name, data in text.items()}
    values[PROGRAM] = SHA
    return "".join(f"{values[name]}  {name}\n" for name in MEMBERS).encode("ascii")


def verify(folder):
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("expected a user-owned kit directory")
    if {entry.name for entry in folder.iterdir()} != {*MEMBERS, CHECKSUMS}:
        raise ValueError("expected only the four kit files; keep personal VMs out of the kit")
    text = content(folder)
    text[CHECKSUMS] = sums(text)
    for name, data in text.items():
        with regular(folder / name, len(data)) as stream:
            if stream.read(len(data)+1) != data:
                raise ValueError(f"unexpected contents: {name}")


def build(folder, source):
    parent = folder.parent.resolve(strict=True)
    if os.path.lexists(folder) or any(parent.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix")):
        raise ValueError("choose a new kit folder in your working directory")
    with tempfile.TemporaryDirectory(prefix=".console-kit-", dir=parent) as tmp:
        stage = Path(tmp) / "kit"
        stage.mkdir(mode=0o700)
        duplicate(source, stage / PROGRAM)
        text = content(stage)
        text[CHECKSUMS] = sums(text)
        for name, data in text.items():
            (stage / name).write_bytes(data)
        for item in stage.iterdir():
            item.chmod(0o400)
        verify(stage)
        publish(stage, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--source", type=Path, default=ROOT / "build" / PROGRAM)
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build and check the kit as a normal user")
    if args.check:
        verify(args.folder)
    else:
        build(args.folder, args.source)
    print(f"Verified console alpha · {args.folder} · {SHA}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        sys.exit(f"console kit: {error}")
