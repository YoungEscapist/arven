#!/usr/bin/env python3
"""Exercise all-or-nothing profile publication and NAR cache checks without VM or network."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / "tools")]
from tools import cache, profiles  # noqa: E402


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(redirect_stdout(io.StringIO()))


class ProfileSet(Sandbox):
    def setUp(self):
        super().setUp()
        self.output = self.root / "set"
        self.objects = self.root / "objects"
        self.stage = self.enterContext(patch.object(profiles.image, "build", side_effect=self.build))

    def build(self, entry, output, objects):
        self.assertEqual(entry.name, output.name + ".nith")
        self.assertEqual(objects, self.objects)
        output.mkdir(parents=True)
        (output / "ready").touch()

    def test_complete_sets(self):
        wanted = {"ninit", "dinit", "apps"}
        for graphical in (False, True):
            if graphical:
                wanted.update(("iwc", "dwr-rattle"))
            dest = self.root / str(graphical)
            profiles.build(dest, graphical, self.objects)
            self.assertEqual({p.parent.name for p in dest.glob("*/ready")}, wanted)
            self.assertEqual(self.stage.call_count, len(wanted))
            self.stage.reset_mock()

    def test_cache_must_not_create_the_target_directory(self):
        for path in (self.output, self.output / "objects"):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    profiles.build(self.output, False, path)
                self.stage.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_failed_object_copy_leaves_no_temporary_files(self):
        self.objects.mkdir()
        original = self.root / "source"
        original.write_bytes(b"sample")

        def fail(src, dest):
            dest.write(src.read(1))
            raise OSError("no space")

        with patch.object(profiles.image.shutil, "copyfileobj", side_effect=fail):
            with self.assertRaisesRegex(OSError, "no space"):
                profiles.image.save_object(original, self.objects)
        self.assertEqual(list(self.objects.iterdir()), [])
        self.assertEqual(original.read_bytes(), b"sample")

    def test_changed_bytes_never_reach_the_cache(self):
        self.objects.mkdir()
        original = self.root / "source"
        original.write_bytes(b"sample")

        def corrupt(src, dest):
            dest.write(src.read() + b"!")

        with patch.object(profiles.image.shutil, "copyfileobj", side_effect=corrupt):
            with self.assertRaisesRegex(ValueError, "changed while caching"):
                profiles.image.save_object(original, self.objects)
        self.assertEqual(list(self.objects.iterdir()), [])

    def test_existing_targets_rejected_before_first_build(self):
        self.output.mkdir()
        (self.output / "keep").write_text("unchanged")
        link = self.root / "dangling"
        link.symlink_to(self.root / "absent")
        for path in (self.output, link):
            with self.assertRaises(FileExistsError):
                profiles.build(path, False, self.objects)
        self.stage.assert_not_called()
        self.assertEqual((self.output / "keep").read_text(), "unchanged")
        self.assertTrue(link.is_symlink())
        self.assertFalse(link.exists())

    def test_failure_drops_the_entire_staging_tree(self):
        def fail(entry, output, objects):
            self.assertFalse(self.output.exists())
            self.build(entry, output, objects)
            if output.name == "dwr-rattle":
                raise OSError("desktop unavailable")

        self.stage.side_effect = fail
        with self.assertRaisesRegex(OSError, "desktop unavailable"):
            profiles.build(self.output, True, self.objects)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_concurrent_creator_keeps_its_empty_directory(self):
        def race(entry, output, objects):
            self.build(entry, output, objects)
            if output.name == "apps":
                self.output.mkdir()

        self.stage.side_effect = race
        with self.assertRaises(FileExistsError):
            profiles.build(self.output, False, self.objects)
        self.assertEqual(list(self.root.iterdir()), [self.output])
        self.assertEqual(list(self.output.iterdir()), [])


class Cache(Sandbox):
    def setUp(self):
        super().setUp()
        self.archives = self.root / "archives"
        self.enterContext(patch.dict(os.environ, {"ARCHIVES": str(self.archives)}, clear=True))
        self.enterContext(patch.object(cache.image, "source", self.root))
        self.enterContext(patch.object(cache.image, "nit", self.root / "nit"))
        self.local = self.root / "configs/console/metadata"
        self.extra = self.root / "nit/tests/fixtures/ripgrep"
        for directory in (self.local, self.extra):
            directory.mkdir(parents=True)
        self.lock = self.local.parent / "apps.lock"
        self.lock.write_bytes((root / "configs/console/apps.lock").read_bytes())
        self.nit = self.enterContext(patch.object(cache.image, "run", return_value="verified\n"))
        self.fetch = self.enterContext(patch.object(cache.sp, "run"))

    def test_offline_check_reuses_selection_under_temporary_root(self):
        cache.check(False)
        self.fetch.assert_not_called()
        self.assertFalse(self.archives.exists())
        closure, install = (call.args for call in self.nit.call_args_list)
        self.assertEqual(closure[1], "closure")
        self.assertEqual(closure[-3:], ("x86_64-linux", "hello", "ripgrep"))
        self.assertEqual(install[1:3], ("install", "--root"))
        self.assertEqual(install[4:6], ("--archives", self.archives))
        self.assertEqual(install[6:], closure[2:])
        self.assertEqual(install[3].parent, closure[3].parent)
        self.assertFalse(install[3].parent.exists())

    def test_malformed_lock_is_rejected_before_fetch(self):
        good = self.lock.read_text()
        for text in ("", "nit-lock-v1\tnit-index-v1\n", good.rsplit("\n", 2)[0],
                     good.replace("hello", "--root", 1)):
            with self.subTest(text=text):
                self.lock.write_text(text)
                with self.assertRaisesRegex(ValueError, "invalid lock"):
                    cache.check(True)
        self.nit.assert_not_called()
        self.fetch.assert_not_called()

    def test_metadata_symlink_or_duplicate_never_reaches_fetch(self):
        alias = self.local / "one.narinfo"
        alias.symlink_to(self.lock)
        with self.assertRaises(ValueError):
            cache.check(True)
        alias.unlink()
        for directory in (self.local, self.extra):
            (directory / alias.name).touch()
        with self.assertRaises(FileExistsError):
            cache.check(True)
        self.nit.assert_not_called()
        self.fetch.assert_not_called()

    def test_unsafe_archive_directory_rejected_before_fetch(self):
        self.archives.mkdir(mode=0o700)
        nar = self.archives / "nar"
        nar.symlink_to(self.extra)
        with self.assertRaises(ValueError):
            cache.check(True)
        nar.unlink()
        self.archives.chmod(0o777)
        with self.assertRaises(ValueError):
            cache.check(True)
        self.fetch.assert_not_called()
        self.assertEqual(list(self.extra.iterdir()), [])

    def test_closure_failure_prevents_download(self):
        self.nit.side_effect = ValueError("unverified")
        with self.assertRaisesRegex(ValueError, "unverified"):
            cache.check(True)
        self.fetch.assert_not_called()
        self.assertFalse(self.archives.exists())

    def test_fetched_data_must_pass_install(self):
        self.nit.side_effect = ["verified\n", ValueError("invalid archive")]
        with self.assertRaisesRegex(ValueError, "invalid archive"):
            cache.check(True)
        self.fetch.assert_called_once()
        self.assertEqual(self.fetch.call_args.kwargs["input"], "verified\n")
        self.assertEqual(self.nit.call_args.args[1], "install")
        self.assertFalse(self.nit.call_args.args[3].parent.exists())


if __name__ == "__main__":
    unittest.main()
