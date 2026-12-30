#!/usr/bin/env python3
"""Check that the UEFI size optimization preserves different library versions."""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from workstation_build import deduplicate


def test(root):
    lib = root / "lib"
    for name in ("panel", "compositor", "curl", "editor", "foot", "installed"):
        (lib / name).mkdir(parents=True)
    for name, value in (("installed", b"v1"), ("panel", b"v1"), ("editor", b"v2"), ("foot", b"v2")):
        (lib / name / "libtest.so.1").write_bytes(value)
    (lib / "curl/libtest.so.1").write_bytes(b"v2")
    (lib / "curl/libtest.so.1").chmod(0o600)
    (lib / "editor/libtest.so.1").chmod(0o755)
    (lib / "foot/libtest.so.1").chmod(0o755)
    (lib / "compositor/other.so.1").write_bytes(b"v1")
    (lib / "compositor/nested").symlink_to("../editor")
    (lib / "panel/test.ini").write_bytes(b"v1")
    assert deduplicate(root) == 4
    assert deduplicate(root) == 0
    for name in ("editor/libtest.so.1", "curl/libtest.so.1", "panel/test.ini", "compositor/other.so.1"):
        assert not (lib / name).is_symlink()
    assert (lib / "panel/libtest.so.1").readlink() == Path("../installed/libtest.so.1")
    assert (lib / "foot/libtest.so.1").readlink() == Path("../editor/libtest.so.1")
    assert (lib / "foot/libtest.so.1").read_bytes() == b"v2"
    assert (lib / "compositor/nested").readlink() == Path("../editor")
    (lib / "setup-lib").symlink_to("editor")
    try:
        deduplicate(root)
    except ValueError:
        pass
    else:
        raise AssertionError("accepted a symbolic runtime folder")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        test(Path(work))
    print("PASS workstation image library identity, modes, relative links and distinct runtimes")
