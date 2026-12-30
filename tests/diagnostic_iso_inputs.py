#!/usr/bin/env python3
"""Check diagnostic ISO CLI inputs in an isolated tree without booting QEMU."""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile

from console_iso_inputs import ROOT, copy_preview, iso, preview


def check_cli(work, media):
    preview(work, 0, "UEFI CD · Linux 7.4.0", "diagnostic", "--iso", "--check")
    for options, message in ((["--vm", "empty"], "--vm requires installer"),
                             (["--tty"], "--iso requires"),
                             (["--network"], "fixed offline UEFI console"),
                             (["--source"], "--iso requires")):
        preview(work, 2, message, "diagnostic", "--iso", *options)

    metadata = media / "BUILD.json"
    initial = json.loads(metadata.read_bytes())
    wrong = json.loads(metadata.read_bytes())
    wrong["diagnostic"]["role"] = "install"
    metadata.write_text(json.dumps(wrong))
    preview(work, 1, "wrong console manifest", "diagnostic", "--iso", "--check")

    # Supply a real image and manifest in the other location. A missing file
    # or an empty directory must not count as a successful role check.
    metadata.write_text(json.dumps(initial))
    installer = media.rename(work / "build/console-iso-7.4")
    (installer / iso.DIAGNOSTIC.name).rename(installer / iso.INSTALL.name)
    preview(work, 1, "unexpected console ISO manifest", "installer", "--iso", "--check")
    initial["file"] = iso.INSTALL.name
    initial["installer"] = initial.pop("diagnostic")
    (installer / "BUILD.json").write_text(json.dumps(initial))
    preview(work, 1, "wrong console manifest", "installer", "--iso", "--check")
    for group in ("tty-vms", "console-vms"):
        if (work / "build" / group).exists():
            raise AssertionError(f"diagnostic checks created {group}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o077)
    iso.verify_kit(args.directory, iso.DIAGNOSTIC)
    with tempfile.TemporaryDirectory(prefix="nx-diagnostic-iso-", dir="/dev/shm") as folder:
        work = Path(folder)
        media = work / "build/diagnostic-iso-7.4"
        shutil.copytree(args.directory, media, copy_function=shutil.copyfile)
        copy_preview(work, args.firmware)
        check_cli(work, media)
    print("PASS isolated diagnostic ISO check, CLI conflicts, installer-path rejection and role validation")
