#!/usr/bin/env python3
"""Reject incompatible kernels before making a VM directory or booting QEMU."""
import argparse
from contextlib import ExitStack, contextmanager
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import console_iso as iso
import workstation
import workstation_kernel as kit


@contextmanager
def rejected(part):
    try:
        yield
    except ValueError as exc:
        if part not in str(exc):
            raise
    else:
        raise AssertionError(f"expected a refusal: {part}")


def test(root, media, baseline, next_kernel):
    with ExitStack() as stack:
        _, details = iso.read_image(media, stack, iso.WORKSTATION, complete=True)
    reference = kit.check(baseline)
    candidate = kit.match(details, next_kernel)
    assert reference["kernel"] == details["system_template"]["kernel"]
    assert candidate["kernel"] != reference["kernel"]
    with rejected("fresh relink"):
        kit.match(details, baseline)
    with rejected("requires a KernShuffle"):
        kit.match({}, next_kernel)
    for field in ("initcalls", "config", "base", "modules", "source", "profile"):
        altered = copy.deepcopy(details)
        altered["kernshuffle"][field] = "a" * 64
        with rejected("incompatible KernShuffle"):
            kit.match(altered, next_kernel)

    metadata = json.loads((media / "BUILD.json").read_bytes())["workstation"]
    for field, value in (("initrd_offset", 0), ("initrd_bytes", 128 << 20), ("initrd_bytes", True),
                         ("kernel", "b"*64), ("base", reference["kernel"]), ("map", "/tmp/file")):
        bad = copy.deepcopy(metadata)
        bad["kernshuffle"][field] = value
        with rejected("invalid KernShuffle metadata"):
            iso.check_edition(bad, iso.WORKSTATION)

    # Atomic replacement never drops the previous layout on a failed handoff.
    current, incoming = root / "pending", root / "incoming"
    current.mkdir()
    (current / "old").touch()
    try:
        kit.publish_next(incoming, current, replace=True)
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("exchanged a missing build")
    assert (current / "old").is_file()
    incoming.mkdir()
    (incoming / "next").touch()
    try:
        kit.publish_next(incoming, current, replace=False)
    except FileExistsError:
        pass
    else:
        raise AssertionError("overwrote a reserved directory")
    kit.publish_next(incoming, current, replace=True)
    assert (current / "next").is_file() and (incoming / "old").is_file()

    bad = root / "bad"
    shutil.copytree(next_kernel, bad)
    with (bad / "bzImage").open("r+b") as output:
        output.seek(-1, os.SEEK_END)
        byte = output.read(1)[0]
        output.seek(-1, os.SEEK_END)
        output.write(bytes([byte ^ 1]))
    with patch.object(iso, "run_command", side_effect=AssertionError("booted a changed image")):
        with rejected("mismatched KernShuffle"):
            workstation.launch(root, name="test", check=False, tcg=False, network=False,
                               kit=media, next_kernel=bad)
    assert not (root / "workstation").exists()
    shutil.copyfile(next_kernel / "bzImage", bad / "bzImage")
    app = bad / "modules" / kit.VERSION / "kernel/crypto/aes.ko"
    app.write_bytes(b"changed")
    with rejected("mismatched KernShuffle"):
        kit.check(bad)
    app.unlink()
    app.symlink_to(next_kernel / app.relative_to(bad))
    with rejected("untrusted kernel input"):
        kit.check(bad)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for arg in ("media", "baseline", "candidate"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory() as work:
        test(Path(work), args.media, args.baseline, args.candidate)
    print("PASS KernShuffle metadata, baseline binding, incompatible relinks, changed kernels, drivers and atomic replacement")
