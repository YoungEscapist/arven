#!/usr/bin/env python3
"""Check explicitly enabled extra applets without installing on the host."""
import hashlib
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
    assert uu.FILE_COMMANDS == ("b2sum", "csplit", "od", "sha512sum", "split")
    assert set(uu.EXPANDED_COMMANDS).isdisjoint(uu.FILE_COMMANDS)
    assert uu.WITH_FILES == tuple(sorted(uu.EXPANDED_COMMANDS + uu.FILE_COMMANDS))
    assert len(uu.WITH_FILES) == 59
    for flags, commands in (({}, uu.COMMANDS), ({"extra": True}, uu.EXPANDED_COMMANDS),
                            ({"files": True}, uu.WITH_FILES)):
        root = work / str(len(commands))
        (root / "etc/nixith").mkdir(parents=True)
        shell = uu.stage(root, **flags)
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
    with patch.object(uu.image, "run", return_value="\n".join(uu.EXPANDED_COMMANDS)):
        try:
            uu.stage(bad, files=True)
        except ValueError as exc:
            assert "applet set mismatch" in str(exc)
        else:
            raise AssertionError("accepted missing file applets")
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


def file_behavior(work):
    binary = Path(os.environ.get("UUTILS_COREUTILS", uu.BINARY)).resolve()
    for name in uu.FILE_COMMANDS:
        (work / name).symlink_to(binary)

    def call(name, *args, data=b"", stdout=sp.PIPE, fails=False):
        result = sp.run([work / name, *args], cwd=work, input=data, stdout=stdout, stderr=sp.PIPE,
                        env={**os.environ, "LC_ALL": "C"}, timeout=10)
        assert result.returncode == int(fails), (args, result.returncode, result.stderr[:300])
        assert bool(result.stderr) == fails, result.stderr[:300]
        return result.stdout

    sample = work / "-данные и байты"
    data = bytes(range(256)) * 2049 + b"\x00\xff"
    sample.write_bytes(data)
    link = work / "вход файл"
    link.symlink_to(sample.name)
    call("split", "-b", "65536", "-d", "--", sample.name, "том ")
    parts = sorted(work.glob("том *"))
    assert [part.name for part in parts] == [f"том {i:02}" for i in range(9)]
    assert [part.stat().st_size for part in parts] == [65536] * 8 + [258]
    assert b"".join(part.read_bytes() for part in parts) == data
    text = "один\n==\nдва\n==\nтри".encode()
    assert call("csplit", "-f", "глава ", "-", "/^==$/", "{*}", data=text).splitlines() == [
        str(len(row.encode())).encode() for row in ("один\n", "==\nдва\n", "==\nтри")]
    assert b"".join(p.read_bytes() for p in sorted(work.glob("глава *"))) == text
    # Compare complete bytes around a 64 KiB boundary to an independent reader.
    dump = call("od", "-An", "-v", "-tx1", "-j", "65531", "-N", "257", link.name)
    assert bytes.fromhex(dump.decode("ascii")) == data[65531:65531 + 257]
    for name, algorithm in (("sha512sum", hashlib.sha512), ("b2sum", hashlib.blake2b)):
        reference = f"{algorithm(data).hexdigest()}  {link.name}\n".encode()
        assert call(name, "--", link.name) == reference
        # With LC_ALL=C the status line shell-quotes non-ASCII names.
        status = call(name, "--check", "-", data=reference)
        assert status.count(b"\n") == 1 and status.endswith(b": OK\n")
        assert call(name, "--quiet", "--check", "-", data=reference) == b""
        other = f"{algorithm(b'').hexdigest()}  {link.name}\n".encode()
        assert b"FAILED" in call(name, "--check", "-", data=other, fails=True)
    no_write = work / "нельзя писать"
    no_write.mkdir(mode=0o500)
    try:
        call("split", "-b", "10", link.name, no_write / "x", fails=True)
        call("csplit", "-f", no_write / "y", "-", "2", data=text, fails=True)
        assert not list(no_write.iterdir())
    finally:
        no_write.chmod(0o700)
    assert sample.read_bytes() == data and link.readlink() == Path(sample.name)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user for permission checks")
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        staging(work)
        behavior(work)
        file_behavior(work)
    print("PASS uutils opt-in, 49/54/59 applets, file parts, checksums, errors, permissions and ENOSPC")
