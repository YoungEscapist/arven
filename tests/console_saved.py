#!/usr/bin/env python3
"""Snapshot failure cases use synthetic data in anonymous RAM files only."""
from contextlib import ExitStack
import io
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_saved as saved  # noqa: E402


class Snapshots(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.stack = stack
        self.build = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/dev/shm")))
        stack.enter_context(patch.object(saved.console, "TARGET", 3 * saved.BLOCK))
        self.esp = dict(sha256="cd"*32)
        self.disk = self.empty()
        self.path = self.build / "console-vms/desk/disk.nx"
        self.data = os.urandom(saved.BLOCK) + saved.ZERO + b"Y"*saved.BLOCK
        os.pwrite(self.disk, self.data, 0)

    def empty(self):
        return saved.console.new_disk(self.stack)

    def test_round_trip_and_bounds(self):
        buffer = io.BytesIO()
        saved.write_disk(buffer, self.disk, self.esp["sha256"])
        data = buffer.getvalue()
        self.assertLess(len(data), 2 * saved.BLOCK)
        for version in (data[:-1], data + b"x", data[1:], b"", data[:64],
                        data[:-32] + bytes(32), data[:200] + b"xyz" + data[203:]):
            with self.assertRaises(ValueError):
                saved.read_disk(io.BytesIO(version), self.empty(), self.esp["sha256"])
        with self.assertRaisesRegex(ValueError, "original installer"):
            saved.read_disk(io.BytesIO(data), self.empty(), "ac"*32)
        target = self.empty()
        saved.read_disk(io.BytesIO(data), target, self.esp["sha256"])
        self.assertEqual(os.pread(target, len(self.data), 0), self.data)

    def test_invalid_frame(self):
        prefix = saved.MAGIC + bytes.fromhex(self.esp["sha256"])
        for chunk in (b"nothing", saved.zlib.compress(saved.ZERO + b"x"),
                      saved.zlib.compress(saved.ZERO) + b"x", saved.zlib.compress(saved.ZERO)[:-1],
                      saved.zlib.compress(b"smaller"), b"x"*(saved.BLOCK + 1025)):
            stream = io.BytesIO(prefix + saved.LENGTH.pack(len(chunk)) + chunk)
            with self.assertRaises(ValueError):
                saved.read_disk(stream, self.empty(), self.esp["sha256"])

    def test_directory_name_and_lock(self):
        for name in ("", "A", "desk/other", "../vm", "bad name", "-", ".", "..", "12", "root\n", "a"*33):
            with self.assertRaises(ValueError):
                saved.name_check(name)
        with self.assertRaises(FileNotFoundError), saved.directory(self.build, "new", create=False):
            self.fail()
        self.assertEqual([], list(self.build.iterdir()))
        with saved.directory(self.build, "desk", create=True) as folder:
            self.assertEqual(stat.S_IMODE(os.fstat(folder).st_mode), 0o700)
            with self.assertRaisesRegex(ValueError, "already in use"), saved.directory(self.build, "desk", create=True):
                self.fail()
        self.path.parent.chmod(0o755)
        with self.assertRaises(ValueError), saved.directory(self.build, "desk", create=False):
            self.fail()

    def test_refuse_symlinks_nonregular_and_shared(self):
        with saved.directory(self.build, "desk", create=True) as folder:
            self.path.symlink_to("unknown")
            with self.assertRaises(ValueError):
                saved.current(folder)
            self.path.unlink()
            os.mkfifo(self.path, 0o600)
            with self.assertRaises(ValueError):
                saved.current(folder)
            self.path.unlink()
            self.path.write_bytes(b"synthetic")
            self.path.chmod(0o600)
            os.link(self.path, self.path.with_name("shared"))
            with self.assertRaises(ValueError):
                saved.current(folder)
        self.path.parent.with_name("other").symlink_to(self.path.parent)
        with self.assertRaises(OSError), saved.directory(self.build, "other", create=True):
            self.fail()

    @patch.object(saved, "clean")
    def test_previous_survives_failed_saves_and_concurrent_replacement(self, clean):
        with saved.directory(self.build, "desk", create=True) as folder:
            self.assertIsNone(saved.restore(folder, self.empty(), self.esp))
            original = saved.save(folder, self.disk, self.esp, None)
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            self.assertEqual(saved.restore(folder, self.empty(), self.esp), original)
            baseline = self.path.read_bytes()
            for operation in ("write_disk", "os.fsync", "os.replace"):
                with self.subTest(operation), patch("console_saved." + operation, side_effect=OSError("test I/O failure")):
                    with self.assertRaises(OSError):
                        saved.save(folder, self.disk, self.esp, original)
                    self.assertEqual(saved.current(folder), original)
                    self.assertEqual(self.path.read_bytes(), baseline)
                    self.assertEqual(os.listdir(folder), ["disk.nx"])
            clean.side_effect = ValueError("dirty")
            with self.assertRaises(ValueError):
                saved.save(folder, self.disk, self.esp, original)
            clean.side_effect = None
            self.path.unlink()
            self.path.write_bytes(b"keep this new file")
            self.path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "changed"):
                saved.save(folder, self.disk, self.esp, original)
            self.assertEqual(self.path.read_bytes(), b"keep this new file")

    @patch.object(saved.console, "ready")
    def test_flags_requiring_recovery(self, ready):
        ready.return_value = False
        with self.assertRaisesRegex(ValueError, "installation incomplete"):
            saved.clean(self.disk, self.esp)
        ready.return_value = True
        offset = (129 << 20) + 1024 + 96
        with patch.object(saved.console, "TARGET", offset + 8):
            disk = self.empty()
        for flags, ro_flags in [(4, 0), (0, 0x10000), (0x246, 0x10001)]:
            os.pwrite(disk, saved.struct.pack("<II", flags, ro_flags), offset)
            with self.assertRaisesRegex(ValueError, "unclean"):
                saved.clean(disk, self.esp)
        os.pwrite(disk, saved.struct.pack("<II", 0x242, 0x1), offset)
        saved.clean(disk, self.esp)

    @patch.object(saved, "clean")
    def test_interrupted_first_save(self, clean):
        with saved.directory(self.build, "desk", create=True) as folder:
            with patch.object(saved.os, "link", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    saved.save(folder, self.disk, self.esp, None)
                self.assertEqual(os.listdir(folder), [])
            leftover = self.path.with_name(".save-leftover")
            leftover.write_bytes(b"partial")
            with self.assertRaisesRegex(ValueError, "nonempty"):
                saved.restore(folder, self.empty(), self.esp)
            self.assertEqual(leftover.read_bytes(), b"partial")
            clean.assert_called_once()

    def test_no_implicit_creation_or_extra_flags(self):
        for args in (["installer", "--vm", "../vm"], ["user", "--vm", "bad"], ["installer", "--vm", "bad", "--source"],
                     ["installer", "--vm", "a", "--vm", "b"], ["installer", "--vm", "abc", "--network"]):
            result = sp.run([sys.executable, ROOT/"preview", *args], cwd=self.build, capture_output=True,
                            timeout=5, env={**os.environ, "QEMU": "/nonexistent"})
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(list(self.build.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
