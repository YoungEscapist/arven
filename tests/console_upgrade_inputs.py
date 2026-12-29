#!/usr/bin/env python3
"""Check offline upgrade refusal, source locking, readback and publication failure."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_upgrade as change
import console_saved as saved


class Upgrade(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.build = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/dev/shm")))
        self.collection = self.build / "tty-vms"
        self.path = self.collection / "old" / saved.SNAPSHOT
        # The QEMU tests exercise the real 512 MiB disks, boot image and GPT.
        stack.enter_context(patch.object(saved.console, "TARGET", 2 * saved.BLOCK))
        stack.enter_context(patch.object(saved, "clean"))
        self.next = {"sha256": "23" * 32}
        self.replace = stack.enter_context(patch.object(change, "replace_boot", return_value=self.next))
        disk = saved.console.new_disk(stack)
        os.pwrite(disk, b"private", saved.BLOCK + 13)
        with saved.directory(self.build, "old", create=True, group="tty-vms") as folder:
            saved.save(folder, disk, change.PREVIOUS["tty-vms"], None)
        self.original = self.path.read_bytes()

    def upgrade(self, old="old", new="new", check=False):
        return change.upgrade(self.build, old, new, serial=True, check=check)

    def untouched(self):
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual([p.name for p in self.collection.iterdir()], ["old"])

    def test_bad_arguments(self):
        for old, new in (("old", "old"), ("../other", "new"), ("old", "new/other"), ("", "new")):
            with self.assertRaises(ValueError):
                self.upgrade(old, new)
        for args in (["installer", "--upgrade-from", "old"], ["user", "--upgrade-from", "old"],
                     ["installer", "--upgrade-from", "old", "--vm", "new", "--tcg"],
                     ["installer", "--upgrade-from", "old", "--vm", "new", "--network"],
                     ["installer", "--upgrade-from", "old", "--upgrade-from", "other", "--vm", "new"]):
            result = sp.run([sys.executable, "-B", ROOT / "preview", *args], cwd=self.build,
                            stdin=sp.DEVNULL, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2, result)
        self.untouched()

    def test_busy_or_aliased_source(self):
        with saved.directory(self.build, "old", create=False, group="tty-vms"):
            with self.assertRaisesRegex(ValueError, "already in use"):
                self.upgrade()
        os.link(self.path, self.path.with_name("duplicate"))
        with self.assertRaises(ValueError):
            self.upgrade()
        self.replace.assert_not_called()
        self.untouched()

    def test_invalid_source(self):
        self.path.write_bytes(self.original[:-3])
        with self.assertRaises(ValueError):
            self.upgrade()
        self.replace.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.original[:-3])
        self.assertFalse((self.collection / "new").exists())

    def test_reserved_names(self):
        dest = self.collection / "new"
        dest.mkdir()
        with self.assertRaises(ValueError):
            self.upgrade()
        self.assertFalse(list(dest.iterdir()))
        dest.rmdir()
        dest.symlink_to("elsewhere")
        with self.assertRaises(ValueError):
            self.upgrade()
        self.assertTrue(dest.is_symlink())
        dest.unlink()
        self.untouched()

    def test_check_only(self):
        self.assertEqual(self.upgrade(check=True), 0)
        self.replace.assert_called_once()
        self.untouched()

    def test_failed_publication(self):
        for target in ("saved.save", "verify_copy", "personal.publish"):
            with self.subTest(target=target), patch("console_upgrade." + target, side_effect=OSError("test I/O")):
                with self.assertRaisesRegex(OSError, "test I/O"):
                    self.upgrade()
                self.untouched()

    def test_failed_readback(self):
        write = saved.save

        def corrupt(folder, *args):
            write(folder, *args)
            os.truncate(f"/proc/self/fd/{folder}/disk.nx", 10)

        with patch.object(saved, "save", side_effect=corrupt):
            with self.assertRaisesRegex(ValueError, "incomplete VM"):
                self.upgrade()
        self.untouched()

    def test_concurrent_reservation(self):
        publish = change.personal.publish

        def reserve(stage, dest):
            dest.mkdir()
            publish(stage, dest)

        with patch.object(change.personal, "publish", side_effect=reserve):
            with self.assertRaises(FileExistsError):
                self.upgrade()
        dest = self.collection / "new"
        self.assertFalse(list(dest.iterdir()))
        dest.rmdir()
        self.untouched()

    def test_copy_and_refuse_overwrite(self):
        self.assertEqual(self.upgrade(), 0)
        target = self.collection / "new" / saved.SNAPSHOT
        self.assertNotEqual(target.stat().st_ino, self.path.stat().st_ino)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            self.upgrade()
        self.assertEqual(self.path.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
