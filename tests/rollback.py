#!/usr/bin/env python3
"""Exercise BIOS trial, kernel panic, automatic rollback and explicit confirmation."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile

from boot import Serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import disk, image  # noqa: E402


def broken_copy(candidate, work):
    """Override only the copy's /init. Trigger a PID 1 failure, not a host reset."""
    overlay = work / "overlay"
    overlay.mkdir()
    init = overlay / "init"
    init.write_text("""#!/bin/sh
/bin/busybox mount -t devtmpfs devtmpfs /dev
echo NIXITH-INJECTED-FAILURE >/dev/console
exit 42
""")
    init.chmod(0o755)
    extra = work / "fault.cpio"
    image.cpio(overlay, extra)
    path = work / "fault"
    path.mkdir()
    for name in ("initrd", "bzImage", "nit.lock", "generation.json"):
        if not stat.S_ISREG((candidate / name).lstat().st_mode):
            raise ValueError(f"unexpected input file type: {name}")
        shutil.copyfile(candidate / name, path / name)
    manifest = path / "generation.json"
    meta = json.loads(manifest.read_text())
    if image.sha(path / "initrd") != meta["initrd"]:
        raise ValueError("input candidate initrd has changed")
    with (path / "initrd").open("ab") as stream:
        stream.write(extra.read_bytes())
    meta["initrd"] = image.sha(path / "initrd")
    manifest.write_text(json.dumps(meta))
    return path


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def boot(raw, *, confirmed, slot, trial=False, panic=False, confirm=False):
    """BIOS is the only boot path. QEMU must stay alive across a guest panic."""
    require(stat.S_ISREG(raw.lstat().st_mode) and raw.stat().st_size == disk.DISK_SIZE,
            "expected the private test disk")
    accel = "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
    drive = {"driver": "raw", "node-name": "testdisk",
             "file": {"driver": "file", "filename": str(raw)}}
    args = [os.environ.get("QEMU", "qemu-system-x86_64"), "-accel", accel, "-m", "640",
            "-smp", "2", "-nodefaults", "-no-user-config", "-display", "none", "-nic", "none",
            "-serial", "stdio", "-blockdev", json.dumps(drive),
            "-device", "virtio-blk-pci,drive=testdisk,bootindex=1"]
    p = sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(p)
    try:
        initial = serial.wait(b"NIXITH-MENU", 40)
        expect = f"NIXITH-ENV confirmed={confirmed} trial={'B' if trial else 'none'}"
        require(expect.encode() in initial, f"missing {expect}")
        require((b"NIXITH-TRIAL-CONSUMED" in initial) == trial, "wrong trial transition")
        if confirm:
            serial.wait(b"executed automatically", 10)
            p.stdin.write(b"b")
            p.stdin.flush()
            serial.wait(b"NIXITH-CONFIRMED B", 10)
        if panic:
            serial.wait(b"NIXITH-BOOT B")
            serial.wait(b"NIXITH-INJECTED-FAILURE", 60)
            serial.wait(b"Kernel panic", 15)
            serial.wait(b"NIXITH-ENV confirmed=A trial=none", 60)
            # No host input or replacement of the disk before the next boot.
        serial.wait(f"NIXITH-BOOT {slot}".encode(), 30)
        startup = serial.wait(b"nixith> ", 60)
        require(b"NIXITH-TTY ninit" in startup, "ninit did not reach the guest console")
        serial.command('test "$(tty)" = /dev/ttyS0')
        serial.command('uname -r | busybox grep -q "^7[.]4[.]"')
        serial.command(f'busybox grep -q "nixith.slot={slot}" /proc/cmdline')
        serial.command('rg --no-config -q "^ID=nixith$" /etc/os-release')
        if slot == "A":
            serial.command('! command -v hello')
        else:
            serial.command('test "$(hello)" = "Hello, world!"')
        serial.send("off")
        output, _ = p.communicate(timeout=25)
        serial.data += output
        require(p.returncode == 0 and b"NIXITH-SHUTDOWN" in serial.data, "unclean poweroff")
        require(serial.data.count(b"Kernel panic") == int(panic), "unexpected panic count")
        require(serial.data.count(b"NIXITH-ENV confirmed=") == 1 + int(panic), "unexpected reboot")
        require(b"NIXITH-ENV-FAILED" not in serial.data and b"WRITE-FAILED" not in serial.data,
                "GRUB failed to persist the selection")
        trace = "B -> panic -> A" if panic else f"{slot} (confirmed)" if confirm else slot
        print(f"PASS {accel} {expect} booted {trace}", flush=True)
    except BaseException:
        print(serial.data[-4500:].decode(errors="replace"), file=sys.stderr)
        raise
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(timeout=10)


def protections(stable, candidate, work):
    for name, kind in (("reserved", "file"), ("symlink", "link"), ("fifo", "fifo")):
        path = work / name
        if kind == "file":
            path.write_bytes(b"untouched")
        elif kind == "link":
            path.symlink_to(work / "absent")
        else:
            os.mkfifo(path)
        try:
            disk.build(stable, candidate, path)
        except FileExistsError:
            pass
        else:
            raise AssertionError(f"accepted existing {name}")
    require((work / "reserved").read_bytes() == b"untouched", "existing data changed")
    require(not (work / "absent").exists(), "followed output symlink")
    # A bad manifest may not publish even a partial image. Use only a new
    # temporary copy and a deliberately truncated lock.
    invalid = work / "invalid"
    invalid.mkdir()
    for name in ("generation.json", "bzImage", "initrd"):
        shutil.copyfile(candidate / name, invalid / name)
    (invalid / "nit.lock").write_bytes(b"truncated")
    try:
        disk.build(stable, invalid, work / "invalid.raw")
    except ValueError as e:
        require("generation hash mismatch" in str(e), str(e))
    else:
        raise AssertionError("accepted changed generation")
    require(not (work / "invalid.raw").exists(), "partial image after validation failure")
    print("PASS existing file, dangling link, FIFO and changed lock refused", flush=True)


def exercise(stable, candidate):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        protections(stable, candidate, work)
        raw = work / "guest.raw"
        fault = broken_copy(candidate, work)
        disk.build(stable, fault, raw, trial=True)
        boot(raw, confirmed="A", slot="A", trial=True, panic=True)
        boot(raw, confirmed="A", slot="A")
        raw.unlink()
        disk.build(stable, candidate, raw, trial=True)
        boot(raw, confirmed="A", slot="B", trial=True)
        boot(raw, confirmed="A", slot="B", confirm=True)
        boot(raw, confirmed="B", slot="B")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stable", type=Path, help="ninit generation with ripgrep only")
    parser.add_argument("candidate", type=Path, help="ninit generation with hello and ripgrep")
    args = parser.parse_args()
    exercise(args.stable, args.candidate)
