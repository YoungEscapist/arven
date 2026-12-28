#!/usr/bin/env python3
"""Exercise offline trial updates only on fresh private 256 MiB QEMU disk files."""
import argparse
import json
import lzma
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess as sp
import sys
import tempfile

import boot
import rollback
import update
from tools import disk, image  # noqa: E402


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


class Fixture:
    def __init__(self, base, original):
        self.base = base
        self.original = original
        self.serial = "NX-" + secrets.token_hex(8)
        self.sha = image.sha(original)

    def inputs(self, tmp, overlay):
        """Pin the exact untouched disk, a per-run ID and both GRUB records."""
        require(disk.DISK_SIZE == 256 << 20 and disk.OFFSET == 1 << 20,
                "unexpected layout for the trial updater")
        initial = tmp / "initial.env"
        armed = tmp / "armed.env"
        disk.environment(initial, trial=False)
        disk.environment(armed, trial=True)
        require(initial.stat().st_size == armed.stat().st_size == 1024,
                "expected the BIOS GRUB environment block")
        drivers = overlay / "trial"
        drivers.mkdir()
        for module in ("drivers/virtio/virtio_ring", "drivers/virtio/virtio",
                       "drivers/virtio/virtio_pci_modern_dev", "drivers/virtio/virtio_pci_legacy_dev",
                       "drivers/virtio/virtio_pci", "drivers/block/virtio_blk",
                       "fs/mbcache", "fs/ext2/ext2"):
            path = image.modules / "7.4.0/kernel" / (module + ".ko")
            data = path.read_bytes() if path.is_file() else lzma.decompress(
                path.with_suffix(".ko.xz").read_bytes())
            require(b"vermagic=7.4.0 " in data, f"not a Linux 7.4.0 module: {module}")
            (drivers / path.name).write_bytes(data)
        return {"NIXITH_TRIAL_SERIAL": self.serial, "NIXITH_TRIAL_SHA": self.sha,
                "NIXITH_INITIAL_ENV": str(initial.resolve()), "NIXITH_ARMED_ENV": str(armed.resolve())}

    def prepare(self, work, candidate, cache):
        self.initrd, self.old, self.new = update.prepare(work, self.base, candidate, cache,
                                                        trial=self.inputs)
        require(self.old["kernel"] == self.new["kernel"] == "7.4.0",
                "expected Linux 7.4.0 for the supplied drivers")

    def exercise(self, *, reject=None, cut=None):
        """Copy the generated disk. The CLI has no input for a target device or disk."""
        with tempfile.TemporaryDirectory(dir=self.original.parent) as tmp:
            raw = Path(tmp) / "trial.raw"
            with raw.open("xb") as out, self.original.open("rb") as source:
                os.fchmod(out.fileno(), 0o600)
                shutil.copyfileobj(source, out, 1 << 20)
                if reject == "tamper":
                    out.seek(disk.DISK_SIZE - 1)
                    out.write(b"\x5a")
                if reject == "size":
                    out.truncate(disk.DISK_SIZE - disk.SECTOR)
            require(stat.S_ISREG(raw.lstat().st_mode) and raw.stat().st_nlink == 1, "bad private disk")
            before = image.sha(raw)
            require((before != self.sha) == (reject in ("tamper", "size")), "wrong test inputs")
            self.guest(raw, reject, cut)
            if reject:
                require(image.sha(raw) == before, f"{reject}: disk changed after refusal")
                print(f"PASS rejected {reject}, entire disk unchanged", flush=True)
                return
            require(image.sha(raw) != before, "trial did not touch the private disk")
            if cut:
                rollback.boot(raw, confirmed="A", slot="A", lock=self.old["lock"],
                              reject_b=cut == "staged")
                print(f"PASS power cut after {cut}, A remains the default", flush=True)
                return
            # From now on only BIOS and the same disk, with no updater overlay.
            for confirmed, slot, trial, confirm in (
                    ("A", "B", True, False), ("A", "A", False, False),
                    ("A", "B", False, True), ("B", "B", False, False)):
                lock = self.new["lock"] if slot == "B" else self.old["lock"]
                rollback.boot(raw, confirmed=confirmed, slot=slot, trial=trial,
                              confirm=confirm, lock=lock)
            print("PASS signed trial B, automatic fallback A, manual confirmation, persistent B",
                  flush=True)

    def guest(self, raw, reject, cut):
        cmd = boot.machine(self.base, network=False)
        require(cmd[cmd.index("-accel") + 1] == "kvm", "this experiment requires KVM")
        cmd[cmd.index("-initrd") + 1] = self.initrd
        cmd[cmd.index("-m") + 1] = "1024"
        flags = f" nixith.update-test=1 nixith.trial-test={self.serial}"
        if cut:
            flags += f" nixith.trial-cut={cut}"
        cmd[cmd.index("-append") + 1] += flags
        dmi = "INVALID" if reject == "firmware" else self.serial
        serial = "INVALID" if reject == "serial" else self.serial
        drive = {"driver": "raw", "node-name": "testdisk",
                 "file": {"driver": "file", "filename": str(raw)}}
        cmd += ["-smbios", f"type=1,manufacturer=NixithTest,product=NixithOfflineUpdate,serial={dmi}",
                "-blockdev", json.dumps(drive),
                "-device", f"virtio-blk-pci,drive=testdisk,serial={serial}"]
        process = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
        tty = boot.Serial(process)
        try:
            update.console(tty, self.old)
            tty.command("! command -v hello && ! command -v kexec")
            op = "nixith-update prepare-trial"
            if reject:
                if reject == "signature":
                    tty.command("busybox cp /fixtures/untrusted.sig /update/manifest.sig")
                result = tty.command("! " + op, timeout=45)
                expected = {"signature": b"invalid update signature",
                            "firmware": b"trial guest identity mismatch",
                            "serial": b"unexpected trial device",
                            "size": b"unexpected trial geometry",
                            "tamper": b"trial disk content mismatch"}
                require(expected[reject] in result and b"NIXITH-TRIAL-DEVICE-OK" not in result,
                        f"wrong reason for rejection: {reject}")
            elif cut:
                tty.send(op)
                tty.wait(f"NIXITH-TRIAL-PAUSED {cut}".encode(), timeout=25)
                # Interrupt only this subprocess, before selection of B.
                process.kill()
                process.wait(timeout=10)
                return
            else:
                result = tty.command(op, timeout=60)
                for marker in (b"NIXITH-UPDATE-VERIFIED", b"NIXITH-TRIAL-DEVICE-OK",
                               b"NIXITH-TRIAL-ARMED confirmed=A trial=B"):
                    require(result.splitlines().count(marker) == 1, f"missing {marker!r}")
                repeated = tty.command("! " + op, timeout=45)
                require(b"trial disk content mismatch" in repeated, "an update applied twice")
                tty.command("! command -v hello && test ! -d /run/trial-disk")
                print("PASS published and re-read B, verified GRUB record, refused repeat", flush=True)
            tty.send("off")
            output, _ = process.communicate(timeout=20)
            tty.data += output
            require(not process.returncode and b"NIXITH-SHUTDOWN" in tty.data
                    and b"Kernel panic" not in tty.data, "unclean VM shutdown")
        except BaseException:
            print(tty.data[-2200:].decode(errors="replace"), file=sys.stderr)
            raise
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)


def run(args):
    with tempfile.TemporaryDirectory(prefix="nixith-trial-") as directory:
        work = Path(directory)
        original = work / "fresh.raw"
        disk.build(args.base, None, original)
        fixture = Fixture(args.base, original)
        fixture.prepare(work, args.candidate, args.cache)
        if args.cases in ("all", "reject"):
            for reason in ("signature", "firmware", "serial", "size", "tamper"):
                fixture.exercise(reject=reason)
        if args.cases in ("all", "power"):
            for cut in ("staged", "published"):
                fixture.exercise(cut=cut)
        if args.cases in ("all", "update"):
            fixture.exercise()
        require(fixture.sha == image.sha(original), "reference disk changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--cache", type=Path, default=image.source / "build/objects")
    parser.add_argument("--cases", choices=("all", "reject", "power", "update"), default="all")
    args = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    run(args)
