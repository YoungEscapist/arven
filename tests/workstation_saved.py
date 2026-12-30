#!/usr/bin/env python3
"""Synthetic workstation media in sealed RAM and snapshots in private tmpfs."""
from contextlib import ExitStack, redirect_stderr
from io import StringIO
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
import workstation_backup as copies  # noqa: E402
import workstation_kernel as relink  # noqa: E402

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

    def closed(self):
        install(self.disk)
        with ws.saved.directory(self.build, "desk", create=True) as folder:
            ws.save(folder, self.disk, self.template, None)
        return self.build / "моя копия.nx"

    def transfer(self, target, *, source="desk", restore=None, template=None):
        return copies.transfer(lambda create: self.build, restore or source, template or self.template,
                               backup=None if restore else target,
                               restore_from=target if restore else None)

    def test_transfer(self):
        target = self.closed()
        original = self.path.read_bytes()
        with ws.saved.directory(self.build, "desk", create=False):
            with self.assertRaisesRegex(ValueError, "already in use"):
                self.transfer(target)
        self.assertFalse(target.exists())
        self.assertEqual(self.transfer(target), 0)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.transfer(target)
        self.assertEqual(self.transfer(target, restore="copy"), 0)
        restored = self.path.parents[1] / "copy/disk.nx"
        self.assertEqual(restored.read_bytes(), original)
        self.assertEqual(restored.stat().st_mode & 0o777, 0o600)
        self.assertEqual(restored.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(len({p.stat().st_ino for p in (restored, self.path, target)}), 3)
        restored.write_bytes(b"untouched")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.transfer(target, restore="copy")
        self.assertEqual(restored.read_bytes(), b"untouched")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(target.read_bytes(), original)

    def test_invalid_backup(self):
        target = self.closed()
        original = self.path.read_bytes()
        target.write_bytes(original[:-1])
        target.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "incomplete VM"):
            self.transfer(target, restore="invalid")
        target.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "original installer"):
            self.transfer(target, restore="invalid", template=dict(self.template, sha256="0" * 64))
        target.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "invalid or shared"):
            self.transfer(target, restore="invalid")
        target.chmod(0o600)
        other = self.build / "link.nx"
        other.hardlink_to(target)
        with self.assertRaisesRegex(ValueError, "invalid or shared"):
            self.transfer(target, restore="invalid")
        other.unlink()
        other.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "invalid or shared"):
            self.transfer(other, restore="invalid")
        with self.assertRaisesRegex(ValueError, "separate"):
            self.transfer(self.path, restore="invalid")
        self.assertFalse((self.path.parents[1] / "invalid").exists())
        self.assertEqual(self.path.read_bytes(), original)

    def test_transfer_race(self):
        target = self.closed()
        original = self.path.read_bytes()
        publish = copies.personal.publish

        def reserve(stage, destination):
            destination.write_bytes(b"reserved")
            publish(stage, destination)

        with patch.object(copies.personal, "publish", side_effect=reserve), self.assertRaises(FileExistsError):
            self.transfer(target)
        self.assertEqual(target.read_bytes(), b"reserved")
        target.unlink()
        with patch.object(copies.os, "fsync", side_effect=OSError), self.assertRaises(OSError):
            self.transfer(target)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.build.glob(".transfer-*")))
        self.assertEqual(self.path.read_bytes(), original)

    def test_relink_failure_keeps_clean_shutdown(self):
        # A tiny Kbuild fixture is sufficient here. The kernel itself never boots.
        self.closed()
        work = self.build / "tree"
        details = {"esp": self.template, "kernshuffle": {"kernel": "1" * 64}}
        for name, field in ((".config", "config"), ("defconfig", "profile"),
                            ("arch/x86/boot/bzImage", "base")):
            path = work / "base" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(field)
            details["kernshuffle"][field] = relink.image.sha(path)
        for name in ("kernel/kernshuffle/build.py", "build/kernshuffle"):
            path = self.build / name
            path.parent.mkdir(parents=True)
            path.touch(mode=0o700)

        def start(check, fn):
            trial = relink.rotation(work, "desk", details, verify_only=check)
            return ws.session(self.build, "desk", lambda stack: (99, details), fn, check=check, trial=trial)

        marker = ws.DATA + 8192
        previous = bytes(4)
        with patch.object(relink, "__file__", str(self.build / "tools/workstation_kernel.py")):
            with patch.object(relink.sp, "Popen") as run:
                unused = Mock()
                original = self.path.read_bytes()
                self.assertEqual(start(True, unused), 0)
                self.assertEqual(self.path.read_bytes(), original)
                run.assert_not_called()
                unused.assert_not_called()

            for result, message, value in ((1, "не удалось перелинковать", b"one!"),
                                           (0, "новый вариант не подготовлен", b"two!"),
                                           (FileNotFoundError(), "сборка не запущена", b"end!")):
                def boot(medium, disk):
                    self.assertIsNone(medium)
                    self.assertEqual(os.pread(disk, 4, marker), previous)
                    os.pwrite(disk, value, marker)
                    return True

                errors = StringIO()
                with self.subTest(message=message), redirect_stderr(errors), patch.object(relink.sp, "Popen") as run:
                    if isinstance(result, OSError):
                        run.side_effect = result
                    else:
                        run.return_value.__enter__.return_value.wait.return_value = result
                    self.assertEqual(start(False, boot), 0)
                    run.assert_called_once()
                    self.assertIn(message, errors.getvalue())
                    self.assertFalse(list(work.glob(".next-*")))
                    with ExitStack() as stack, ws.saved.directory(self.build, "desk", create=False) as folder:
                        fresh = ws.console.new_disk(stack)
                        ws.restore(folder, fresh, self.template)
                        self.assertEqual(os.pread(fresh, 4, marker), value)
                previous = value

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
