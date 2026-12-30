#!/usr/bin/env python3
"""Check the optional uutils layer without installing commands on the host."""
from pathlib import Path
import os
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
    assert b"/run/safe-profile" in uu.stage(root)
    folder = root / "libexec/uutils"
    assert set(os.listdir(folder)) == {"coreutils", *uu.COMMANDS}
    assert not (root / "bin").exists()
    assert not (folder / "coreutils").stat().st_mode & 0o6000
    assert (root / "etc/nixith/coreutils").read_text().splitlines()[1].split() == list(uu.COMMANDS)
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


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        verify(Path(work))
    print("PASS pinned Rust coreutils, isolated shell paths, mode and edition checks")
