#!/usr/bin/env python3
"""Check the headless installer, display filter and serial media without QEMU."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import zipfile
from unittest.mock import patch

from console_portable import altered, require, run
from serial_tui import END, OPEN, Screen
from vm_console_tty import verify_archive

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_tty as app  # noqa: E402


def dimensions():
    for value, expected in (((120, 40), (120, 40)), ((0, 0), (80, 24)), ((1, 1), (20, 8)),
                            ((65535, 65535), (400, 160)), ((63, 0), (63, 24))):
        with patch.object(app.os, "get_terminal_size", return_value=value):
            require(app.dimensions() == expected, "terminal dimensions failed to clamp")
    with patch.object(app.os, "get_terminal_size", side_effect=OSError):
        require(app.dimensions() == (80, 24), "no terminal fallback missing")


def display():
    text = "Привет, NixithOS".encode()
    frames = [
        (b"\x1b[8;056;240tHello", b"Hello"),
        (b"\x1b[?25l\x1b[2J\x1b[H\x1b[1;36m" + text + b"\x1b[0m\x1b[?25h", None),
        (b"\x1b[?1049h\x1b[4;20Hx\x1b[?1049l", None),
        (b"\x1b]0;title\x07OK\x1b]52;c;ignored\x1b\\!", b"OK!"),
        (b"\x1bPignored\x1b\\\x1b[?1000h\x1b[6n\x1b[?2004h", b""),
        (b"\x1b[" + b"5"*8192 + b"mnext", b"next"),
    ]
    for data, expected in frames:
        for step in (1, 7, len(data)):
            screen = app.Display()
            output = b"".join(screen.feed(data[offset:offset+step]) for offset in range(0, len(data), step))
            require(output == (expected if expected is not None else data), "incorrectly filtered terminal output")
            require(not screen.alternate and len(screen.params) <= 65, "inconsistent terminal state")
    screen = app.Display()
    screen.feed(b"\x1b[?1049h")
    require(screen.alternate, "alternate screen was not tracked")


def installer_frames():
    data = bytearray(OPEN)
    screen = Screen(data, (24, 80))
    first = b"\x1b[?25l\x1b[0m\x1b[2J\x1b[H\x1b[2;3H\x1b[38;2;1;2;3m" + "Диск".encode() + END
    update = b"\x1b[2;5H  \x1b[24;80H!" + END
    for byte in first[:-1]:
        data.append(byte)
        require(not screen.refresh(), "accepted an incomplete installer frame")
    data.extend(first[-1:] + update)
    require(screen.refresh() and screen.text.splitlines()[1] == "  Диск", "incorrect initial screen")
    require(screen.refresh() and screen.text.splitlines()[1] == "  Ди"
            and screen.text.endswith(" " * 79 + "!"), "incorrect incremental screen")
    require(not screen.refresh(), "replayed an old installer frame")


def flags(work, archive):
    result = run(archive, work, "--check")
    require(result.returncode == 0 and b"Linux 7.4.0" in result.stdout and b"ttyS0" in result.stdout,
            "standalone installer verification failed")
    for args, reason in [
        (["--network"], b"unrecognized arguments"),
        (["--device", "vda"], b"unrecognized arguments"),
        (["--disk", "unused"], b"unrecognized arguments"),
        (["--ch"], b"unrecognized arguments"),
        (["--tty"], b"unrecognized arguments"),
        (["--vm", "../vm"], b"use a VM name"),
        (["--vm", ""], b"use a VM name"),
        (["--vm", "one", "--vm", "two"], b"only once"),
        (["--vm", "desk"], b"interactive terminal"),
        (["--vm", "desk", "--check"], b"no installation saved for VM desk"),
        (["--tcg", "--check"], b"not allowed"),
        ([], b"interactive terminal"),
    ]:
        result = run(archive, work, *args)
        require(result.returncode and reason in result.stderr and b"Traceback" not in result.stderr,
                f"unexpected handling of {args}")
    for args in [["user", "--tty"], ["diagnostic", "--tty"], ["installer", "--tty", "--source"],
                 ["installer", "--tty", "--network"], ["installer", "--tty", "--home", "not-a-path"]]:
        result = sp.run([sys.executable, "-B", ROOT / "preview", *args], cwd=work, stdin=sp.DEVNULL,
                        stdout=sp.PIPE, stderr=sp.PIPE, timeout=10)
        require(result.returncode == 2 and b"Traceback" not in result.stderr, f"invalid preview option {args}")
    require(list(work.iterdir()) == [archive], "flag handling left files on the host")


def exercise(source, work):
    verify_archive(source)
    archive = work / "Терминал NixithOS.pyz"
    with source.open("rb") as old, archive.open("xb") as new:
        while chunk := old.read(1 << 20):
            new.write(chunk)
    verify_archive(archive)
    with zipfile.ZipFile(archive) as image:
        app.inspect(image)
    before = archive.stat()
    flags(work, archive)
    for change, error in (("disk.raw", b"digest"), ("OVMF_CODE.fd", b"digest"),
                          ("manifest.json", b"manifest checksum"), ("extra", b"archive members"),
                          ("duplicate", b"archive members")):
        bad = work / "modified.pyz"
        altered(archive, bad, change)
        result = run(bad, work, "--check")
        require(result.returncode and error in result.stderr and b"Traceback" not in result.stderr,
                f"unexpected handling of damaged {change}")
        bad.unlink()
    require(list(work.iterdir()) == [archive] and archive.stat().st_ctime_ns == before.st_ctime_ns,
            "archive verification left files on the host")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    dimensions()
    display()
    installer_frames()
    with tempfile.TemporaryDirectory(prefix="nx-tty-check-", dir="/dev/shm") as folder:
        exercise(args.archive, Path(folder))
    print("PASS serial display, isolated check, 17 invalid CLI combinations and five damaged archives")


if __name__ == "__main__":
    main()
