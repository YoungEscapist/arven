#!/usr/bin/env python3
"""Fast, diskless checks for retaining and re-opening an installer test bundle."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import installer as check


class SavedInstaller(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "saved"
        self.launch = self.enterContext(patch.object(check, "_guest"))
        self.enterContext(patch.object(check.installer, "build", self.make_disc))
        self.enterContext(redirect_stdout(io.StringIO()))

    def make_disc(self, stable, candidate, cd):
        with cd.open("xb") as file:
            file.write(b"unit-test-only")
        return {"serial": "NX-0011223344556677", "sha256": check.image.sha(cd),
                "size": cd.stat().st_size, "disk_sha256": "a" * 64}

    def save(self):
        check.exercise(None, None, self.output)
        self.assertEqual(self.launch.call_count, 5)
        self.launch.reset_mock()

    def test_existing_targets_rejected(self):
        (self.root / "file").write_bytes(b"untouched")
        (self.root / "empty").mkdir()
        (self.root / "link").symlink_to(self.root / "absent")
        os.mkfifo(self.root / "pipe")
        for path in self.root.iterdir():
            inode = path.lstat().st_ino
            with self.assertRaises(FileExistsError):
                check.exercise(None, None, path)
            self.assertEqual(path.lstat().st_ino, inode)
        self.assertEqual((self.root / "file").read_bytes(), b"untouched")
        self.assertFalse((self.root / "absent").exists())
        self.launch.assert_not_called()

    def test_racing_directory_survives(self):
        self.launch.side_effect = lambda *args: self.output.mkdir(exist_ok=True)
        with self.assertRaises(FileExistsError):
            check.exercise(None, None, self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_vm_failure_does_not_publish(self):
        self.launch.side_effect = AssertionError("installation failed")
        with self.assertRaisesRegex(AssertionError, "installation failed"):
            check.exercise(None, None, self.output)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_replay_uses_a_private_snapshot(self):
        self.save()
        # The source copy might be replaced after validation. The VM must
        # only see the initial regular file in the test's private directory.
        def inspect(cd, info):
            original = self.output / check.CD
            self.assertFalse(cd.samefile(original))
            original.write_bytes(b"changed")
            self.assertEqual(cd.read_bytes(), b"unit-test-only")
            self.assertEqual(info["sha256"], check.image.sha(cd))

        self.launch.side_effect = inspect
        check.replay(self.output)
        self.launch.assert_called_once()

    def test_refuse_damaged_and_nonregular_inputs_before_boot(self):
        self.save()
        alias = self.root / "alias"
        alias.symlink_to(self.output)
        with self.assertRaises(OSError):
            check.replay(alias)
        for file in list(self.output.iterdir()):
            data = file.read_bytes()
            file.write_bytes(data + b"#")
            with self.assertRaisesRegex(AssertionError, "SHA256SUMS"):
                check.replay(self.output)
            file.unlink()
            os.mkfifo(file)
            with self.assertRaisesRegex(AssertionError, "regular file"):
                check.replay(self.output)
            file.unlink()
            copy = self.root / file.name
            copy.write_bytes(data)
            file.symlink_to(copy)
            with self.assertRaisesRegex(AssertionError, "regular file"):
                check.replay(self.output)
            file.unlink()
            copy.rename(file)
        self.launch.assert_not_called()

    def test_bad_metadata_refused_even_with_new_sums(self):
        self.save()
        meta = self.output / check.META
        saved = json.loads(meta.read_bytes())
        for key, value in (("serial", "NX-0011223344556677,foo=1"), ("kernel", "other"),
                           ("sha256", "0" * 64), ("disk_sha256", "missing"), ("size", -1),
                           ("format", "unknown"), ("unexpected", True)):
            with self.subTest(field=key):
                meta.write_text(json.dumps({**saved, key: value}))
                (self.output / check.SUMS).write_bytes(check._checksums(self.output))
                with self.assertRaises(AssertionError):
                    check.replay(self.output)
        self.launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
