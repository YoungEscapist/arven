#!/usr/bin/env python3
"""Exercise only new private temporary targets, never an externally chosen disk."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile

import rollback

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import disk, image, installer  # noqa: E402


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def _guest(cd, info, refusal=None):
    """The only writable device is one file created in this function."""
    with tempfile.TemporaryDirectory() as work:
        target = Path(work) / "blank.raw"
        with target.open("xb") as stream:
            target.chmod(0o600)
            stream.truncate(disk.DISK_SIZE - (512 if refusal == "size" else 0))
            if refusal == "not-empty":
                stream.seek(disk.DISK_SIZE - 1)
                stream.write(b"\x01")
        require(stat.S_ISREG(target.lstat().st_mode), "unexpected test disk")
        require(stat.S_ISREG(cd.lstat().st_mode) and image.sha(cd) == info["sha256"],
                "unexpected CD image")
        expected = info["serial"]
        dmi = "INVALID" if refusal == "firmware" else expected
        serial = "INVALID" if refusal == "serial" else expected
        before = image.sha(target)
        drive = {"driver": "raw", "node-name": "testdisk",
                 "file": {"driver": "file", "filename": str(target)}}
        optical = {"driver": "raw", "node-name": "testcd", "read-only": True,
                   "file": {"driver": "file", "filename": str(cd), "read-only": True}}
        cmd = [os.environ.get("QEMU", "qemu-system-x86_64"), "-accel", "kvm", "-m", "1024",
               "-smp", "2", "-nodefaults", "-no-user-config", "-no-reboot", "-display", "none",
               "-nic", "none", "-serial", "stdio", "-smbios",
               f"type=1,manufacturer=NixithTest,product=DisposableVM,serial={dmi}",
               "-blockdev", json.dumps(optical), "-device", "ide-cd,drive=testcd,bootindex=1",
               "-blockdev", json.dumps(drive), "-device",
               f"virtio-blk-pci,drive=testdisk,serial={serial}", "-boot", "strict=on"]
        try:
            run = sp.run(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT, timeout=100)
        except sp.TimeoutExpired as e:
            print((e.output or b"").decode(errors="replace"), file=sys.stderr)
            raise
        log = run.stdout.decode(errors="replace").replace("\r", "")
        require(not run.returncode and "ISOLINUX" in log and "Kernel panic" not in log, log)
        after = image.sha(target)
        if refusal:
            require(f"NIXITH-INSTALL-REFUSED {refusal}\n" in log, log)
            require("NIXITH-INSTALL-WRITE" not in log and "NIXITH-INSTALL-OK" not in log, log)
            require(after == before, "rejected disk changed")
            print(f"PASS {refusal} refused, disk unchanged", flush=True)
            return
        require("NIXITH-INSTALL-WRITE" in log and f"NIXITH-INSTALL-OK {after}\n" in log, log)
        require(after == info["disk_sha256"] and after != before, "payload differs after shutdown")
        print(f"PASS installed {disk.DISK_SIZE} bytes and verified {after}", flush=True)
        # Reboot separately from that exact disk, with no CD and no -kernel.
        rollback.boot(target, confirmed="A", slot="B", trial=True)


def exercise(stable, candidate):
    with tempfile.TemporaryDirectory() as tmp:
        cd = Path(tmp) / "test.iso"
        info = installer.build(stable, candidate, cd)
        print(f"El Torito ISO {info['size']} bytes", flush=True)
        for refusal in ("firmware", "serial", "size", "not-empty", None):
            _guest(cd, info, refusal)
        require(image.sha(cd) == info["sha256"], "test CD changed")
        try:
            installer.build(stable, candidate, cd)
        except FileExistsError:
            pass
        else:
            raise AssertionError("existing ISO accepted as output")
        print("PASS read-only ISO, exclusively created output", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stable", type=Path, help="ninit generation with ripgrep")
    parser.add_argument("candidate", type=Path, help="ninit generation with ripgrep and hello")
    args = parser.parse_args()
    exercise(args.stable, args.candidate)
