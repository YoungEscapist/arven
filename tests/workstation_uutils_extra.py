#!/usr/bin/env python3
"""Check explicitly enabled extra applets without installing on the host."""
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import workstation_uutils as uu


def staging(work):
    assert len(uu.COMMANDS) == len(set(uu.COMMANDS)) == 49
    assert uu.EXTRA_COMMANDS == ("base32", "basenc", "cksum", "fmt", "numfmt")
    assert set(uu.COMMANDS).isdisjoint(uu.EXTRA_COMMANDS)
    assert uu.EXPANDED_COMMANDS == tuple(sorted(uu.COMMANDS + uu.EXTRA_COMMANDS))
    assert len(uu.EXPANDED_COMMANDS) == 54
    for extra, commands in ((False, uu.COMMANDS), (True, uu.EXPANDED_COMMANDS)):
        root = work / str(extra)
        (root / "etc/nixith").mkdir(parents=True)
        shell = uu.stage(root, extra=extra) if extra else uu.stage(root)
        assert shell == uu.SHELL
        folder = root / "libexec/uutils"
        assert set(os.listdir(folder)) == {"coreutils", *commands}
        assert not (root / "bin").exists()
        assert not (folder / "coreutils").stat().st_mode & 0o6000
        assert (root / "etc/nixith/coreutils").read_text().splitlines() == [
            "uutils 0.13.0", " ".join(commands)]
        assert all((folder / name).readlink() == Path("coreutils") for name in commands)
    bad = work / "bad"
    bad.mkdir()
    fake = work / "fake"
    fake.write_bytes(b"not the pinned binary")
    with patch.dict(os.environ, UUTILS_COREUTILS=str(fake)):
        try:
            uu.stage(bad, extra=True)
        except ValueError as exc:
            assert "pinned uutils" in str(exc)
        else:
            raise AssertionError("accepted unpinned binary")
    available = "\n".join(uu.COMMANDS)
    with patch.object(uu.image, "run", return_value=available):
        try:
            uu.stage(bad, extra=True)
        except ValueError as exc:
            assert "applet set mismatch" in str(exc)
        else:
            raise AssertionError("accepted missing extra applets")
    assert not list(bad.iterdir())
    try:
        uu.stage(bad, True)
    except TypeError:
        pass
    else:
        raise AssertionError("extra must be keyword-only")


def behavior(work):
    binary = Path(os.environ.get("UUTILS_COREUTILS", uu.BINARY)).resolve()
    for name in uu.EXTRA_COMMANDS:
        (work / name).symlink_to(binary)

    def call(name, *args, data=b"", stdout=sp.PIPE):
        return sp.run([work / name, *args], cwd=work, input=data, stdout=stdout,
                      stderr=sp.PIPE, env={**os.environ, "LC_ALL": "C"}, timeout=5)

    sample = work / "-данные вход"
    sample.write_bytes(b"foo\n")
    link = work / "-ссылка"
    link.symlink_to(sample.name)
    empty = work / "-пустой"
    empty.write_bytes(b"")
    empty_link = work / "-ссылка пустой"
    empty_link.symlink_to(empty.name)
    cases = (
        ("base32", ("--", link.name), b"MZXW6CQ=\n"),
        ("basenc", ("--base16", "--", link.name), b"666F6F0A\n"),
        ("cksum", ("--", empty_link.name), os.fsencode("4294967295 0 " + empty_link.name + "\n")),
        ("fmt", ("-w", "6", "--", link.name), b"foo\n"),
        ("numfmt", ("--to=iec",), b"1.0K\n"),
    )
    for name, args, expected in cases:
        result = call(name, *args, data=b"1024\n" if name == "numfmt" else b"")
        assert (result.returncode, result.stdout, result.stderr) == (0, expected, b""), result
    for name, args, data in (
        ("base32", ("-d",), b"!\n"),
        ("basenc", ("--base16", "-d"), b"GG\n"),
        ("cksum", ("--invalid",), b""),
        ("fmt", ("-w", "invalid"), b"foo\n"),
        ("numfmt", ("--from=iec",), b"invalid\n"),
    ):
        result = call(name, *args, data=data)
        assert result.returncode != 0 and result.stderr, result
    for name, args in (
        ("base32", ()), ("basenc", ("--base16",)),
        ("cksum", ()), ("fmt", ()),
    ):
        sample.chmod(0)
        try:
            result = call(name, *args, "--", link.name)
            assert result.returncode != 0 and b"Permission denied" in result.stderr, result
        finally:
            sample.chmod(0o600)
        result = call(name, *args, "--", "missing-input")
        assert result.returncode != 0 and b"No such file or directory" in result.stderr, result
    encoded = call("base32", data=b"\x00\xff")
    decoded = call("base32", "-d", data=encoded.stdout)
    assert decoded.returncode == 0 and decoded.stdout == b"\x00\xff", decoded
    converted = call("numfmt", "--from=iec", data=b"1K\n")
    assert converted.returncode == 0 and converted.stdout == b"1024\n", converted
    wrapped = call("fmt", "-w", "7", data=b"one two three\n")
    assert wrapped.returncode == 0 and wrapped.stdout == b"one two\nthree\n", wrapped
    full = Path("/dev/full")
    device = full.stat()
    assert stat.S_ISCHR(device.st_mode) and device.st_rdev == os.makedev(1, 7)
    for name, args, _ in cases:
        with full.open("wb") as target:
            result = call(name, *args, data=b"1024\n" if name == "numfmt" else b"", stdout=target)
        assert result.returncode != 0 and b"No space left on device" in result.stderr, result
    assert sample.read_bytes() == b"foo\n"
    assert link.readlink() == Path(sample.name)
    assert empty.read_bytes() == b"" and empty_link.readlink() == Path(empty.name)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user for permission checks")
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        staging(work)
        behavior(work)
    print("PASS uutils extra opt-in, 49/54 applets, links, errors, permissions and ENOSPC")
