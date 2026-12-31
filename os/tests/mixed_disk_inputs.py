#!/usr/bin/env python3
"""Reject anything other than a private fixed-size RAM disk before invoking QEMU."""
from contextlib import ExitStack
import fcntl
import os
import sys
import tempfile
import unittest

from source_case import ROOT
import image
import mixed_disk as disk


class MediumTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.kernel = ROOT / "tests/mixed_disk_inputs.py"
        self.digest = image.sha(self.kernel)
        self.cmd = ["-append", "quiet"]
        self.fds = []
        self.fd = disk.allocate(self.stack)

    def rejected(self, fd, phase="seed", digest=None, medium=disk.SOURCE):
        with self.assertRaises(ValueError):
            disk.attach(self.cmd, self.fds, self.kernel, (fd, phase, digest or self.digest), medium)
        self.assertEqual(self.cmd, ["-append", "quiet"])
        self.assertEqual(self.fds, [])

    def wrong(self, name=disk.SOURCE.label, size=disk.SIZE, seals=disk.SEALS):
        fd = os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        self.stack.callback(os.close, fd)
        os.ftruncate(fd, size)
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, seals)
        return fd

    def test_kind(self):
        with tempfile.TemporaryFile() as f:
            f.truncate(disk.SIZE)
            self.rejected(f.fileno())
        self.rejected(self.wrong(name="other"))
        self.rejected(self.wrong(size=disk.SIZE - 1))
        self.rejected(self.wrong(seals=fcntl.F_SEAL_GROW))

    def test_inputs(self):
        self.rejected(self.fd, "unlisted")
        self.rejected(self.fd, digest="0" * 64)
        self.rejected(self.fd, "resume")
        os.pwrite(self.fd, b"!", disk.SIZE - 1)
        self.rejected(self.fd)

    def test_superblock(self):
        os.pwrite(self.fd, b"\x53\xef", 1024 + 0x38)
        self.rejected(self.fd, "resume")
        os.pwrite(self.fd, b"NIXITH-MIXED", 1024 + 0x78)
        disk.check_ext4(self.fd)
        self.rejected(self.fd, "after-services")
        self.rejected(self.fd, "seed")
        os.pwrite(self.fd, b"\x04", 1024 + 0x60)
        self.rejected(self.fd, "resume")
        disk.check_ext4(self.fd, recovery=True)
        self.rejected(self.fd, "cut-services")

    def test_project_restarts_require_a_dirty_source_disk(self):
        os.pwrite(self.fd, b"\x53\xef", 1024 + 0x38)
        os.pwrite(self.fd, disk.SOURCE.volume, 1024 + 0x78)
        for step in disk.SOURCE_PUBLICATION:
            self.rejected(self.fd, "after-" + step)
            self.rejected(self.fd, "cut-" + step + "-extra")
        os.pwrite(self.fd, b"\x04", 1024 + 0x60)
        for step in disk.SOURCE_PUBLICATION:
            self.rejected(self.fd, "cut-" + step)
            cmd, fds = ["-append", "quiet"], []
            disk.attach(cmd, fds, self.kernel, (self.fd, "after-" + step, self.digest))
            self.assertEqual(fds, [self.fd])
            self.assertEqual(cmd[1], "quiet nixith.mixed-boot=after-" + step)
        access = disk.allocate(self.stack, disk.ACCESS)
        os.pwrite(access, b"\x53\xef", 1024 + 0x38)
        os.pwrite(access, disk.ACCESS.volume, 1024 + 0x78)
        for step in disk.SOURCE_PUBLICATION:
            self.rejected(access, "cut-" + step, medium=disk.ACCESS)

    def test_separate_lab_media(self):
        access = disk.allocate(self.stack, disk.ACCESS)
        self.rejected(access)
        self.rejected(self.fd, medium=disk.ACCESS)
        self.rejected(access, "resume", medium=disk.ACCESS)
        self.rejected(access, "cut-graph", medium=disk.ACCESS)
        self.rejected(access, "cut-revoke", medium=disk.ACCESS)
        self.rejected(access, digest="0" * 64, medium=disk.ACCESS)
        with tempfile.TemporaryFile() as f:
            f.truncate(disk.SIZE)
            self.rejected(f.fileno(), medium=disk.ACCESS)
        self.rejected(self.wrong(name=disk.ACCESS.label, seals=0), medium=disk.ACCESS)
        disk.attach(self.cmd, self.fds, self.kernel, (access, "seed", self.digest), disk.ACCESS)
        self.assertIn("nixith.access-boot=seed", self.cmd[1])
        self.assertEqual(self.fds, [access])
        self.assertEqual(self.cmd[-1], "virtio-blk-pci,drive=state,serial=NIXITH-ACCESS-74")

    def test_access_volume_and_checkpoint(self):
        fd = disk.allocate(self.stack, disk.ACCESS)
        os.pwrite(fd, b"\x53\xef", 1024 + 0x38)
        os.pwrite(fd, b"NIXITH-MIXED", 1024 + 0x78)
        self.rejected(fd, "cut-password", medium=disk.ACCESS)
        os.pwrite(fd, b"NIXITH-ACCESS", 1024 + 0x78)
        disk.check_ext4(fd, disk.ACCESS)
        self.rejected(fd, "after-password", medium=disk.ACCESS)
        os.pwrite(fd, b"\x04", 1024 + 0x60)
        self.rejected(fd, "cut-password", medium=disk.ACCESS)
        disk.check_ext4(fd, disk.ACCESS, recovery=True)
        for line in ("NIT-REBOOT cut=started", "NX-REBOOT cut=pending", "NX-REBOOT cut=started extra"):
            cmd = [sys.executable, "-I", "-c", f"print({line!r})"]
            with self.assertRaisesRegex(ValueError, "exited before checkpoint"):
                disk.power_cut(cmd, ROOT, [], "cut-started", disk.ACCESS)

    def test_encrypted_medium_is_distinct(self):
        media = disk.ENCRYPTED
        fd = disk.allocate(self.stack, media)
        self.rejected(fd, medium=disk.ACCESS)
        self.rejected(self.fd, medium=media)
        self.rejected(disk.allocate(self.stack, disk.ACCESS), medium=media)
        self.rejected(fd, "cut-pending", medium=media)
        self.rejected(fd, "cut-graph", medium=media)
        os.pwrite(fd, b"LUKS\xba\xbe\x00\x02", 0)
        self.rejected(fd, "after-pending", medium=media)
        os.pwrite(fd, b"NX-ACCESS-LAB", 24)
        self.rejected(fd, "after-pending", medium=media)
        os.pwrite(fd, b"51da3770-5717-4527-930c-f65541573401", 168)
        disk.check_luks(fd)
        self.rejected(fd, medium=media)
        self.rejected(fd, "after-pending", digest="0" * 64, medium=media)
        os.pwrite(fd, b"\x01", 7)
        self.rejected(fd, "after-pending", medium=media)

    def test_exact_checkpoint(self):
        for line in ("NIT-REBOOT cut=packages\n", "NIT-REBOOT cut=graph extra\n", "NIT-REBOOT cut=graph"):
            cmd = [sys.executable, "-I", "-c", f"import sys; sys.stdout.write({line!r})"]
            with self.assertRaisesRegex(ValueError, "exited before checkpoint"):
                disk.power_cut(cmd, ROOT, [], "cut-graph")
        with self.assertRaisesRegex(ValueError, "unexpected interruption"):
            disk.power_cut([], ROOT, [], "resume")

    def test_fresh(self):
        disk.attach(self.cmd, self.fds, self.kernel, (self.fd, "seed", self.digest))
        self.assertEqual(self.fds, [self.fd])
        self.assertEqual(self.cmd.count("-drive"), 1)
        self.assertIn(f"file=/proc/self/fd/{self.fd},", self.cmd[self.cmd.index("-drive") + 1])
        with self.assertRaises(ValueError):
            disk.attach(self.cmd, self.fds, self.kernel, (self.fd, "seed", self.digest))


if __name__ == "__main__":
    unittest.main()
