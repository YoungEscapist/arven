"""Offline publication checks for fetch-archives.py. No external commands are run."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

script = Path(__file__).with_name("fetch-archives.py")
url = "nar/" + "0" * 52 + ".nar.zst"
record = f"/nix/store/example\tsha256:example\t8\tzstd\t{url}\t0\n"


class Fetch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "archives"
        self.dest = self.cache / url
        self.dest.parent.mkdir(parents=True, mode=0o700)
        self.cache.chmod(0o700)
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(sys, "argv", [str(script), str(self.cache)]))
        self.curl = self.enterContext(patch.object(sp, "run", side_effect=self.download))

    def download(self, cmd, *, check):
        self.assertEqual(cmd[0:2], ["curl", "-q"])
        self.assertEqual(cmd[-1], "https://cache.nixos.org/" + url)
        self.assertTrue(check)
        file = Path(cmd[cmd.index("--output") + 1])
        self.assertEqual(file.parent.parent, self.dest.parent)
        file.write_bytes(b"download")

    def fetch(self, records=record):
        with patch.object(sys, "stdin", io.StringIO(records)):
            runpy.run_path(str(script), run_name="__main__")

    def test_duplicates_and_existing_regular_file_download_only_once(self):
        self.fetch(record * 2)
        inode = self.dest.stat().st_ino
        self.fetch()
        self.curl.assert_called_once()
        self.assertEqual(self.dest.stat().st_ino, inode)
        self.assertEqual(self.dest.read_bytes(), b"download")
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_concurrent_publisher_keeps_its_file(self):
        def race(*args, **kwargs):
            self.download(*args, **kwargs)
            self.dest.write_bytes(b"already published")

        self.curl.side_effect = race
        self.fetch()
        self.assertEqual(self.dest.read_bytes(), b"already published")
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_concurrent_link_survives_and_is_rejected(self):
        def race(*args, **kwargs):
            self.download(*args, **kwargs)
            self.dest.symlink_to(self.root / "missing")

        self.curl.side_effect = race
        with self.assertRaisesRegex(SystemExit, "regular file"):
            self.fetch()
        self.assertTrue(self.dest.is_symlink())
        self.assertFalse((self.root / "missing").exists())
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_nonregular_destination_is_never_followed_or_replaced(self):
        for kind in ("missing", "link", "fifo", "directory"):
            with self.subTest(kind=kind):
                if kind == "directory":
                    self.dest.mkdir()
                elif kind == "fifo":
                    os.mkfifo(self.dest)
                else:
                    self.dest.symlink_to(script.resolve() if kind == "link" else self.root / "absent")
                try:
                    inode = self.dest.lstat().st_ino
                    with self.assertRaisesRegex(SystemExit, "regular file"):
                        self.fetch()
                    self.assertEqual(self.dest.lstat().st_ino, inode)
                    self.curl.assert_not_called()
                finally:
                    if kind == "directory":
                        self.dest.rmdir()
                    else:
                        self.dest.unlink()

    def test_symlinked_archive_directory_is_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()
        self.dest.parent.rmdir()
        self.dest.parent.symlink_to(outside)
        with self.assertRaisesRegex(SystemExit, "directory"):
            self.fetch()
        self.curl.assert_not_called()
        self.assertEqual(list(outside.iterdir()), [])

    def test_shared_cache_write_access_is_rejected(self):
        self.cache.chmod(0o777)
        with self.assertRaisesRegex(SystemExit, "directory"):
            self.fetch()
        self.curl.assert_not_called()

    def test_download_must_be_a_regular_file(self):
        def link(cmd, *, check):
            output = Path(cmd[cmd.index("--output") + 1])
            output.symlink_to(self.root / "missing")

        self.curl.side_effect = link
        with self.assertRaisesRegex(SystemExit, "regular file"):
            self.fetch()
        self.assertEqual(list(self.dest.parent.iterdir()), [])

    def test_invalid_archive_path_rejects_entire_batch_before_fetch(self):
        with self.assertRaisesRegex(SystemExit, "archive URL"):
            self.fetch(record + record.replace(url, "nar/../invalid"))
        self.curl.assert_not_called()

    def test_failed_download_is_cleaned_up(self):
        def fail(*args, **kwargs):
            self.download(*args, **kwargs)
            raise sp.CalledProcessError(1, ["curl"])

        self.curl.side_effect = fail
        with self.assertRaises(sp.CalledProcessError):
            self.fetch()
        self.assertEqual(list(self.dest.parent.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
