#!/usr/bin/env python3
"""Synthetic workstation media in sealed RAM and snapshots in private tmpfs."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import workstation_saved as ws  # noqa: E402

SIZE = 512 << 20
LAST = SIZE // 512 - 1
ID = uuid.UUID("01234567-89ab-4cde-8012-3456789abcde")
OFFSET = 4096


def install(disk, kind=ws.LUKS):
    protective = (bytes(446) + b"\x00\x00\x02\x00\xee\xff\xff\xff"
                  + struct.pack("<II", 1, LAST) + bytes(48) + b"\x55\xaa")
    os.pwrite(disk, protective, 0)
    table = bytearray(16384)
    for index, guid, prefix, first, last, name in (
        (0, ws.console.vm.ESP, "41", 2048, 264191, "Nixith Boot"),
        (128, kind, "81", 264192, LAST - 2048, "Nixith Data"),
    ):
        part = uuid.UUID(prefix + ID.hex[2:])
        struct.pack_into("<16s16sQQQ72s", table, index, guid.bytes_le, part.bytes_le,
                         first, last, 0, name.encode("utf-16le"))
    for here, other, start in ((1, LAST, 2), (LAST, 1, LAST - 32)):
        header = bytearray(512)
        struct.pack_into("<8sIIIIQQQQ16sQIII", header, 0, b"EFI PART", 65536, 92, 0, 0,
                         here, other, 34, LAST - 33, ID.bytes_le, start, 128, 128, zlib.crc32(table))
        struct.pack_into("<I", header, 16, zlib.crc32(header[:92]))
        os.pwrite(disk, header, here * 512)
        os.pwrite(disk, table, start * 512)
    os.pwrite(disk, ID.hex.encode(), (1 << 20) + OFFSET)
    os.pwrite(disk, b"LUKS\xba\xbe\x00\x02", ws.DATA)
    os.pwrite(disk, b"21234567-89ab-4cde-8012-3456789abcde", ws.DATA + 168)


class Workstation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        digest = hashlib.sha256(bytes(OFFSET))
        digest.update(b"0123456789abcdef" * 2)
        digest.update(bytes((128 << 20) - OFFSET - 32))
        cls.template = dict(offset=OFFSET, sha256=digest.hexdigest())

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.stack = stack
        self.build = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/dev/shm")))
        self.path = self.build / "console-vms/desk/disk.nx"
        self.disk = ws.console.new_disk(stack)

    def test_blank_partial_and_unbounded(self):
        self.assertFalse(ws.ready(self.disk, self.template))
        with self.assertRaises(ValueError):
            ws.clean(self.disk, self.template)
        os.pwrite(self.disk, b"x", SIZE // 2)
        with self.assertRaises(ValueError):
            ws.ready(self.disk, self.template)
        fd = os.memfd_create("nx-console-preview")
        self.addCleanup(os.close, fd)
        os.ftruncate(fd, SIZE)
        with self.assertRaises(ValueError):
            ws.ready(fd, self.template)

    def test_layout(self):
        install(self.disk)
        self.assertTrue(ws.ready(self.disk, self.template))
        for pos in (450, 511, 528, SIZE - 496, 1024, SIZE - 33 * 512, 1 << 20,
                    (1 << 20) + OFFSET, ws.DATA, ws.DATA + 7, ws.DATA + 168):
            with self.subTest(pos=pos):
                old = os.pread(self.disk, 1, pos)
                os.pwrite(self.disk, bytes([old[0] ^ 1]), pos)
                with self.assertRaises(ValueError):
                    ws.ready(self.disk, self.template)
                os.pwrite(self.disk, old, pos)
        install(self.disk, uuid.UUID("0fc63daf-8483-4772-8e79-3d69d8477de4"))
        with self.assertRaisesRegex(ValueError, "Nixith Data"):
            ws.ready(self.disk, self.template)

    def run_vm(self, boot, check=False):
        return ws.session(self.build, "desk", lambda stack: (99, {"esp": self.template}),
                          boot, check=check)

    def test_session(self):
        def boot(medium, disk):
            if medium is not None:
                install(disk)
                return True
            self.assertTrue(self.path.exists())
            os.pwrite(disk, b"discard", ws.DATA + 8192)
            return False

        with self.assertRaises(ValueError):
            self.run_vm(lambda medium, disk: False)
        self.assertFalse(self.path.exists())
        with self.assertRaises(ValueError):
            self.run_vm(boot)
        original = self.path.read_bytes()
        unused = Mock()
        self.assertEqual(self.run_vm(unused, check=True), 0)
        unused.assert_not_called()

        def login(medium, disk):
            self.assertIsNone(medium)
            self.assertEqual(os.pread(disk, 7, ws.DATA + 8192), bytes(7))
            os.pwrite(disk, b"persist", ws.DATA + 8192)
            return True

        with patch.object(ws.saved, "write_disk", side_effect=OSError), self.assertRaises(OSError):
            self.run_vm(login)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.run_vm(login), 0)
        self.assertNotEqual(self.path.read_bytes(), original)
        self.path.write_bytes(original[:-1])
        with self.assertRaises(ValueError):
            self.run_vm(unused)
        unused.assert_not_called()


if __name__ == "__main__":
    unittest.main()
