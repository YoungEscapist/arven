#!/usr/bin/env python3
"""Check GRUB environment publication and input refusals without QEMU or a disk build."""
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest
from unittest.mock import patch

import rollback
from tools import disk


class TrialEnvironment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "grubenv"

    def test_trial_needs_b(self):
        with patch.object(disk, "_stage") as stage:
            with self.assertRaisesRegex(ValueError, "candidate generation"):
                disk.build(self.root, None, self.root / "disk.raw", trial=True)
            stage.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_paths_are_untouched(self):
        self.output.write_bytes(b"untouched")
        (self.root / "dir").mkdir()
        (self.root / "link").symlink_to(self.root / "missing")
        os.mkfifo(self.root / "pipe")
        with patch.object(sp, "run") as run:
            for path in self.root.iterdir():
                inode = path.lstat().st_ino
                with self.subTest(path=path.name), self.assertRaises(FileExistsError):
                    disk.environment(path, trial=True)
                self.assertEqual(path.lstat().st_ino, inode)
            run.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"untouched")
        self.assertFalse((self.root / "missing").exists())

    def test_initial_state(self):
        for trial, mode in ((False, "none"), (True, "B")):
            path = self.root / mode
            disk.environment(path, trial=trial)
            entries = sp.check_output(["grub-editenv", path, "list"], text=True, timeout=10)
            self.assertCountEqual(entries.splitlines(), ["confirmed=A", f"trial={mode}"])

    def test_invalid_result_is_not_published(self):
        with patch.object(sp, "check_output", return_value="confirmed=B\ntrial=B\n"):
            with self.assertRaisesRegex(ValueError, "unexpected GRUB environment"):
                disk.environment(self.output, trial=True)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_publication_race(self):
        def race(*args, **kwargs):
            self.output.write_bytes(b"reserved")
            return "confirmed=A\ntrial=none\n"

        with patch.object(sp, "check_output", side_effect=race):
            with self.assertRaises(FileExistsError):
                disk.environment(self.output, trial=False)
        self.assertEqual(self.output.read_bytes(), b"reserved")
        self.assertEqual(list(self.root.iterdir()), [self.output])

    def test_grub_menu_syntax(self):
        sp.run(["grub-script-check"], input=disk.MENU, text=True, check=True, timeout=10)

    def test_bad_lock_digests_cannot_reach_console(self):
        with patch.object(sp, "Popen") as launch:
            for value in ("", "b" * 63, "0" * 65, "a" * 64 + "\n", "$" * 64, 42):
                with self.subTest(value=value), self.assertRaisesRegex(AssertionError, "lock digest"):
                    rollback.boot(self.output, confirmed="A", slot="A", lock=value)
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
