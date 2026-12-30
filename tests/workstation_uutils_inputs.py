#!/usr/bin/env python3
"""Check the optional uutils layer without installing commands on the host."""
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import console_iso as iso
import workstation_uutils as uu


def verify(root):
    (root / "etc/nixith").mkdir(parents=True)
    fake = root / "fake"
    fake.write_bytes(b"not an executable")
    with patch.dict(os.environ, UUTILS_COREUTILS=str(fake)):
        try:
            uu.stage(root)
        except ValueError as exc:
            assert "pinned uutils" in str(exc)
        else:
            raise AssertionError("accepted a different executable")
    assert not (root / "libexec").exists()
    shell = uu.stage(root)
    assert b"/run/safe-profile" in shell and b"/run/nx-busybox" in shell
    folder = root / "libexec/uutils"
    assert set(os.listdir(folder)) == {"coreutils", *uu.COMMANDS}
    assert not (root / "bin").exists()
    assert not (folder / "coreutils").stat().st_mode & 0o6000
    assert (root / "etc/nixith/coreutils").read_text().splitlines() == [
        "uutils 0.13.0", " ".join(uu.COMMANDS),
    ]
    for name in uu.COMMANDS:
        assert (folder / name).readlink() == Path("coreutils")
    for edition, tag in ((iso.INSTALL, "uutils-0.13.0"), (iso.WORKSTATION, "invalid")):
        try:
            iso.check_edition({"edition": "workstation" if edition == iso.WORKSTATION else None,
                               "coreutils": tag}, edition)
        except ValueError as exc:
            assert "unknown workstation coreutils" in str(exc)
        else:
            raise AssertionError("accepted wrong coreutils metadata")


def verify_text_commands(work):
    # The staged ELF loader path is guest-relative. Use the same pinned binary
    # and applet symlink names with the host loader for these behavior checks.
    binary = Path(os.environ.get("UUTILS_COREUTILS", uu.BINARY)).resolve()
    text = uu.TEXT_COMMANDS + uu.ADDITIONAL_TEXT_COMMANDS
    for name in text:
        (work / name).symlink_to(binary)

    def call(name, *args, data=b"", stdout=sp.PIPE):
        return sp.run([work / name, *args], cwd=work, input=data, stdout=stdout,
                      stderr=sp.PIPE, env={**os.environ, "LC_ALL": "C.UTF-8"}, timeout=5)

    sample = work / "-данные вход"
    sample.write_bytes(b"a\nb\n")
    link = work / "-ссылка на вход"
    link.symlink_to(sample.name)
    other = work / "второй вход"
    other.write_bytes(b"b\nc\n")
    sample.chmod(0o400)

    cases = (
        ("base64", ("--", link.name), b"YQpiCg==\n"),
        ("comm", ("-23", "--", link.name, other.name), b"a\n"),
        ("fold", ("-w", "1", "--", link.name), b"a\nb\n"),
        ("nl", ("-ba", "-w1", "-s:", "--", link.name), b"1:a\n2:b\n"),
        ("paste", ("-d", ":", "--", link.name, other.name), b"a:b\nb:c\n"),
        ("expand", ("-t4", "--", link.name), b"a\nb\n"),
        ("unexpand", ("-a", "-t4", "--", link.name), b"a\nb\n"),
        ("join", ("--", link.name, other.name), b"b\n"),
        ("tac", ("--", link.name), b"b\na\n"),
        ("tsort", ("--", link.name), b"a\nb\n"),
    )
    assert {name for name, _, _ in cases} == set(text)
    for name, args, expected in cases:
        result = call(name, *args)
        assert (result.returncode, result.stdout, result.stderr) == (0, expected, b""), result

    decoded = call("base64", "-d", data=b"AP8=\n")
    assert (decoded.returncode, decoded.stdout) == (0, b"\x00\xff"), decoded
    folded = call("fold", "-w", "2", data="абв\n".encode())
    assert (folded.returncode, folded.stdout) == (0, "аб\nв\n".encode()), folded

    for name, args, data in (
        ("base64", ("-d",), b"%bad\n"), ("comm", ("-4",), b""),
        ("fold", ("-w", "0"), b"abc\n"), ("nl", ("-b", "invalid"), b"abc\n"),
        ("paste", ("--invalid",), b"a\n"),
        ("expand", ("-t0",), b"x\n"), ("unexpand", ("-t0",), b"x\n"),
        ("tac", ("--invalid",), b"a\n"), ("join", ("--invalid",), b""),
        ("tsort", (), b"unpaired\n"),
    ):
        result = call(name, *args, data=data)
        assert result.returncode == 1 and not result.stdout and result.stderr, result

    tabs = "я\t1\n".encode()
    spaced = call("expand", "-t4", data=tabs)
    assert spaced.returncode == 0 and spaced.stdout == "я   1\n".encode(), spaced
    reverted = call("unexpand", "-a", "-t4", data=spaced.stdout)
    assert reverted.returncode == 0 and reverted.stdout == tabs, reverted
    cycle = call("tsort", data=b"a b\nb a\n")
    assert cycle.returncode == 1 and cycle.stderr
    sample.chmod(0)
    try:
        for name, args, _ in cases:
            result = call(name, *args)
            assert result.returncode == 1 and b"Permission denied" in result.stderr, result
    finally:
        sample.chmod(0o400)

    sample.unlink()
    for name, args, _ in cases:
        result = call(name, *args)
        assert result.returncode == 1 and b"No such file or directory" in result.stderr, result

    full = Path("/dev/full")
    device = full.stat()
    assert stat.S_ISCHR(device.st_mode) and device.st_rdev == os.makedev(1, 7), device
    sample.write_bytes(b"a\nb\n")
    for name, args, _ in cases:
        with full.open("wb") as target:
            result = call(name, *args, stdout=target)
        assert result.returncode == 1 and b"No space left on device" in result.stderr, result
    assert sample.read_bytes() == b"a\nb\n" and link.readlink() == Path(sample.name)


def verify_session_commands(work):
    binary = Path(os.environ.get("UUTILS_COREUTILS", uu.BINARY)).resolve()
    for name in uu.SESSION_COMMANDS:
        (work / name).symlink_to(binary)

    def call(name, *args):
        return sp.run([work / name, *args], cwd=work, input=b"", capture_output=True,
                      env={"LC_ALL": "C", "NX_SAMPLE": "ok"}, timeout=5)

    for name, args, expected in (
        ("arch", (), os.uname().machine),
        ("printenv", ("NX_SAMPLE",), "ok"),
        ("pwd", ("-P",), str(work.resolve())),
    ):
        result = call(name, *args)
        assert (result.returncode, result.stdout, result.stderr) == (0, os.fsencode(expected) + b"\n", b""), result
    groups = call("groups")
    assert groups.returncode == 0 and groups.stdout.strip() and not groups.stderr, groups
    tty = call("tty")
    assert (tty.returncode, tty.stdout, tty.stderr) == (1, b"not a tty\n", b""), tty
    for name, arg in (("arch", "extra"), ("groups", "--invalid"), ("pwd", "-Z"),
                      ("printenv", "NX_MISSING_SAMPLE"), ("tty", "-s")):
        result = call(name, arg)
        assert result.returncode == 1 and not result.stdout, result


def verify_tee_failover(work):
    assert "tee" in uu.COMMANDS
    binary = Path(os.environ.get("UUTILS_COREUTILS", uu.BINARY)).resolve()
    tee = work / "tee"
    tee.symlink_to(binary)
    full = Path("/dev/full")
    device = full.stat()
    assert stat.S_ISCHR(device.st_mode) and device.st_rdev == os.makedev(1, 7), device

    good = work / "good"
    for payload in (b"tee keeps the stream\n", bytes(range(256)) * 1025 + b"end"):
        for destinations in ((full, good), (good, full)):
            good.unlink(missing_ok=True)
            result = sp.run([tee, *destinations], cwd=work, input=payload, capture_output=True,
                            env={**os.environ, "LC_ALL": "C"}, timeout=5)
            assert result.returncode == 1, (destinations, result.returncode)
            assert result.stdout == payload
            assert b"/dev/full" in result.stderr and b"No space left on device" in result.stderr, result.stderr
            assert good.read_bytes() == payload


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user for the permission checks")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        verify(root)
        verify_text_commands(root)
        verify_session_commands(root)
        verify_tee_failover(root)
    print("PASS pinned Rust coreutils, shell scope, 10 text and 5 session applets, arguments, links, permissions, ENOSPC and tee with one failed destination")
