#!/usr/bin/env python3
"""Exercise only new private temporary targets, never an externally chosen disk."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile

import rollback

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import disk, image, installer  # noqa: E402


CD = "nixith-test.iso"
META = "installer.json"
SUMS = "SHA256SUMS"
FORMAT = "nixith-vm-iso-1"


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


def _checksums(folder):
    return "".join(f"{image.sha(folder / name)}  {name}\n" for name in (CD, META)).encode()


def _verify(folder):
    """Check a private snapshot, including the serial embedded in QEMU arguments."""
    require((folder / SUMS).read_bytes() == _checksums(folder), "SHA256SUMS mismatch")
    info = json.loads((folder / META).read_bytes())
    require(isinstance(info, dict) and set(info) == {
        "format", "kernel", "size", "serial", "sha256", "disk_sha256"
    }, "unexpected installer metadata")
    require(info["format"] == FORMAT and info["kernel"] == "7.4.0", "expected Linux 7.4.0")
    require(isinstance(info["serial"], str) and re.fullmatch("NX-[a-f0-9]{16}", info["serial"]),
            "invalid test serial")
    require(isinstance(info["disk_sha256"], str)
            and re.fullmatch("[a-f0-9]{64}", info["disk_sha256"]), "invalid disk hash")
    cd = folder / CD
    require(type(info["size"]) is int and info["size"] == cd.stat().st_size
            and image.sha(cd) == info["sha256"], "unexpected CD image")
    return info


def _snapshot(source, folder):
    # Pin every input by descriptor, refusing links or devices before reading.
    # QEMU only sees a private copy whose checksums have been checked.
    directory = os.open(source, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name, limit in ((META, 4096), (SUMS, 512), (CD, 2 * disk.DISK_SIZE)):
            fd = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=directory)
            try:
                entry = os.fstat(fd)
                require(stat.S_ISREG(entry.st_mode) and 0 < entry.st_size <= limit,
                        f"expected a bounded regular file: {name}")
                with open(f"/proc/self/fd/{fd}", "rb") as src, (folder / name).open("xb") as dst:
                    left = entry.st_size
                    while left:
                        data = src.read(min(left, 1 << 20))
                        require(data, f"truncated {name}")
                        dst.write(data)
                        left -= len(data)
                    require(not src.read(1), f"size changed: {name}")
            finally:
                os.close(fd)
    finally:
        os.close(directory)
    return _verify(folder)


def replay(source):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        info = _snapshot(source, folder)
        print(f"PASS saved ISO {info['sha256']} (Linux {info['kernel']})", flush=True)
        _guest(folder / CD, info)
        require(_verify(folder) == info, "saved CD changed during replay")


def exercise(stable, candidate, save=None):
    if save is not None:
        if os.path.lexists(save):
            raise FileExistsError(f"refusing existing path: {save}")
        save.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=save.parent if save is not None else None) as tmp:
        bundle = Path(tmp) / "verified"
        bundle.mkdir(mode=0o700)
        cd = bundle / CD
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
        if save is not None:
            info.update(format=FORMAT, kernel="7.4.0")
            (bundle / META).write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
            (bundle / SUMS).write_bytes(_checksums(bundle))
            require(_verify(bundle) == info, "saved metadata mismatch")
            image.publish(bundle, save)
            print(f"PASS published tested ISO under {save}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stable", type=Path, nargs="?", help="ninit generation with ripgrep")
    parser.add_argument("candidate", type=Path, nargs="?", help="generation with ripgrep and hello")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--save", type=Path, metavar="NEW_DIR", help="retain the tested ISO")
    mode.add_argument("--from-verified", type=Path, metavar="DIR", help="retest a local saved ISO")
    args = parser.parse_args()
    if args.from_verified is not None:
        if args.stable is not None or args.candidate is not None:
            parser.error("--from-verified does not take generation paths")
        replay(args.from_verified)
    else:
        if args.stable is None or args.candidate is None:
            parser.error("two generations required to build the installer")
        exercise(args.stable, args.candidate, args.save)
