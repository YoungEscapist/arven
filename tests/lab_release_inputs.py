#!/usr/bin/env python3
"""Verify lab export boundaries on synthetic files, without importing or booting a guest."""
from contextlib import redirect_stdout
import hashlib
import io
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import lab_release  # noqa: E402


class LabRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "kit"
        self.entries = {"lab.pyz": b"demo", "examples/one.nith": b"example\n"}

    def publish(self, target, files, title="lab"):
        with redirect_stdout(io.StringIO()):
            lab_release.publish(target, title, "lab.pyz", files)

    def test_exact_members_modes_and_reproducibility(self):
        self.publish(self.output, self.entries)
        another = self.root / "second"
        self.publish(another, dict(reversed(self.entries.items())))
        self.assertNotIn("SHA256SUMS", self.entries)
        first = self.output / "lab.tar.gz"
        self.assertEqual(first.read_bytes(), (another / first.name).read_bytes())
        expected = {**self.entries, "SHA256SUMS": lab_release.checksum(self.entries)}
        with tarfile.open(first, "r:gz") as archive:
            for item in archive.getmembers():
                self.assertTrue(item.isreg() and item.name.startswith("lab/"))
                name = item.name.removeprefix("lab/")
                path = self.output / name
                self.assertEqual(archive.extractfile(item).read(), expected.pop(name))
                self.assertEqual(path.read_bytes(), archive.extractfile(item).read())
                self.assertEqual(item.mode, 0o500 if name == "lab.pyz" else 0o400)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), item.mode)
        self.assertFalse(expected)
        digest = hashlib.sha256(first.read_bytes()).hexdigest()
        self.assertEqual((self.output / "archive.sha256").read_text(), f"{digest}  lab.tar.gz\n")

    def test_new_private_destination_required(self):
        self.output.mkdir()
        link = self.root / "link"
        link.symlink_to(self.output)
        for target in self.output, link:
            with self.assertRaises((ValueError, FileExistsError)):
                self.publish(target, self.entries)
        self.assertFalse(list(self.output.iterdir()))
        self.assertTrue(link.is_symlink())

    def test_rejects_noncanonical_entries_and_missing_launcher(self):
        for key in ("../escape", "/abs", "a/../b", "a//b", "q\nline", "archive.sha256",
                    "SHA256SUMS", "lab.tar.gz", ".", ""):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.publish(self.output, {**self.entries, key: b"bad"})
        for name in ("", ".", "..", "dir/lab"):
            with self.assertRaises(ValueError):
                self.publish(self.output, self.entries, name)
        with self.assertRaises(ValueError):
            self.publish(self.output, {})
        self.assertFalse(list(self.root.iterdir()))


if __name__ == "__main__":
    unittest.main()
