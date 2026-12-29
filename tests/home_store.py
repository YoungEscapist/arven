#!/usr/bin/env python3
"""Exercise only private disposable guest-home histories, without QEMU."""
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import home_store as home  # noqa: E402


class HomeStore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.parent = self.work / "private parent"
        self.parent.mkdir()
        self.path = self.parent / "дом"

    def initialize(self):
        with home.Store(self.path) as store:
            self.assertEqual(store.publish(b"first"), 1)
        return next(self.path.glob("*.nxh"))

    def reject(self, path=None, number=None):
        with self.assertRaises((ValueError, OSError)), home.Store(path or self.path, number):
            self.fail("unexpectedly accepted home state")

    def test_new_path_and_abandoned_session_write_nothing(self):
        with home.Store(self.path) as store:
            self.assertEqual((store.data, store.number, store.latest), (None, 0, 0))
            self.assertFalse(self.path.exists())
        with self.assertRaises(ValueError):
            store.publish(b"after close")
        with self.assertRaises(RuntimeError), home.Store(self.path):
            raise RuntimeError("interrupted")
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_generations_and_save_from_previous(self):
        first = self.initialize()
        self.assertEqual(first.name, f"00000001-{hashlib.sha256(b'first').hexdigest()}.nxh")
        with home.Store(self.path) as store:
            self.assertEqual((store.data, store.number, store.latest), (b"first", 1, 1))
            self.assertEqual(store.publish(b"\x00\xffsecond"), 2)
        with home.Store(self.path, 1) as store:
            self.assertEqual((store.data, store.number, store.latest), (b"first", 1, 2))
            self.assertEqual(store.publish(b"third"), 3)
            self.assertEqual((store.data, store.number, store.latest), (b"third", 3, 3))
        with home.Store(self.path, 2) as store:
            self.assertEqual(store.data, b"\x00\xffsecond")
        with home.Store(self.path) as store:
            self.assertEqual(store.data, b"third")
        self.assertEqual(first.read_bytes(), b"first")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o700)
        for file in self.path.iterdir():
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        self.assertEqual(list(self.parent.iterdir()), [self.path])

    def test_bad_numbers_and_wrong_type(self):
        self.reject(number=1)
        self.initialize()
        for number in (-1, 0, 2, "1", True, 1.0):
            with self.subTest(number=number):
                self.reject(number=number)

    def test_exact_limit_and_oversized_input(self):
        data = bytes(home.MAX)
        with home.Store(self.path) as store:
            for bad in (None, "text", bytearray(), data + b"x"):
                with self.assertRaises(ValueError):
                    store.publish(bad)
            self.assertFalse(self.path.exists())
            store.publish(data)
        with home.Store(self.path) as store:
            self.assertEqual(store.data, data)
        with next(self.path.glob("*.nxh")).open("ab") as out:
            out.write(b"more")
        self.reject()

    def test_corruption_allows_explicit_recovery(self):
        self.initialize()
        with home.Store(self.path) as store:
            store.publish(b"later")
        damaged = next(self.path.glob("00000002-*"))
        damaged.write_bytes(b"other")
        self.reject()
        with home.Store(self.path, 1) as store:
            self.assertEqual(store.data, b"first")
            self.assertEqual(store.publish(b"recovered"), 3)
        self.assertEqual(damaged.read_bytes(), b"other")

    def test_existing_unrelated_objects(self):
        self.reject(self.parent / "missing/subdir")
        self.path.mkdir(mode=0o700)
        self.reject()
        self.assertEqual(list(self.path.iterdir()), [])
        note = self.path / "do not replace"
        note.write_text("owner data")
        self.reject()
        self.reject(note)
        self.assertEqual(note.read_text(), "owner data")

    def test_bad_marker_permissions_and_extras(self):
        version = self.initialize()
        marker = self.path / "format"
        marker.write_bytes(b"something else")
        self.reject()
        marker.write_bytes(home.FORMAT)
        for path, mode in ((self.path, 0o700), (marker, 0o600), (version, 0o600)):
            path.chmod(mode | 0o040)
            self.reject()
            path.chmod(mode)
        (self.path / "extra").write_text("unexpected")
        self.reject()
        self.assertEqual(version.read_bytes(), b"first")

    def test_no_aliases_or_fifo(self):
        version = self.initialize()
        alias = self.work / "alias"
        alias.symlink_to(self.path)
        self.reject(alias)
        other = self.work / "other"
        other.symlink_to(self.parent)
        self.reject(other / self.path.name)
        for name in (version, self.path / "format"):
            saved = self.work / "original"
            name.rename(saved)
            name.symlink_to(saved)
            self.reject()
            name.unlink()
            os.link(saved, name)
            self.reject()
            name.unlink()
            os.mkfifo(name, 0o600)
            self.reject()
            name.unlink()
            saved.rename(name)
        self.assertEqual(version.read_bytes(), b"first")

    def test_incomplete_or_duplicate_numbering(self):
        first = self.initialize()
        for number in ("00000000", "00000001", "00000003"):
            extra = self.path / f"{number}-{'0' * 64}.nxh"
            extra.touch(mode=0o600)
            self.reject()
            extra.unlink()
        self.assertEqual(first.read_bytes(), b"first")

    def test_lock_survives_first_publish(self):
        with home.Store(self.path) as store:
            store.publish(b"first")
            self.reject()
            store.publish(b"second")
        with home.Store(self.path) as store:
            self.reject(number=1)
            self.assertEqual(store.data, b"second")

    def test_two_fresh_sessions_and_racing_destination(self):
        with home.Store(self.path) as older, home.Store(self.path) as newer:
            newer.publish(b"winner")
            with self.assertRaises(ValueError):
                older.publish(b"loser")
        with home.Store(self.path) as store:
            self.assertEqual(store.data, b"winner")

    def test_no_replace_at_rename(self):
        publish = home.personal.publish

        def occupy(source, destination):
            destination.mkdir()
            publish(source, destination)

        with home.Store(self.path) as store, patch.object(home.personal, "publish", occupy):
            with self.assertRaises(FileExistsError):
                store.publish(b"lost")
        self.assertEqual(list(self.path.iterdir()), [])
        self.assertEqual(list(self.parent.iterdir()), [self.path])

    def test_parent_replaced_during_write(self):
        write = home._write
        moved = self.work / "moved"

        def replace(path, data):
            write(path, data)
            if path.name == "format":
                self.parent.rename(moved)
                self.parent.mkdir()

        with home.Store(self.path) as store, patch.object(home, "_write", replace):
            with self.assertRaises(ValueError):
                store.publish(b"lost")
        self.assertEqual(list(self.parent.iterdir()), [])
        self.assertEqual(list(moved.iterdir()), [])

    def test_store_replaced_during_session(self):
        self.initialize()
        moved = self.work / "moved"
        with home.Store(self.path) as store:
            self.path.rename(moved)
            self.path.mkdir(mode=0o700)
            with self.assertRaises(ValueError):
                store.publish(b"lost")
        self.assertEqual(list(self.path.iterdir()), [])
        with home.Store(moved) as store:
            self.assertEqual(store.latest, 1)

    def test_concurrent_file_change(self):
        version = self.initialize()
        with home.Store(self.path) as store:
            version.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                store.publish(b"lost")
        self.assertEqual(list(self.path.glob("*.nxh")), [version])

    def test_fsync_failure_before_rename(self):
        for existing in (False, True):
            if existing:
                self.initialize()
            with home.Store(self.path) as store, patch.object(os, "fsync", side_effect=OSError("test")):
                with self.assertRaises(OSError):
                    store.publish(b"lost")
            self.assertEqual(list(self.parent.iterdir()), [self.path] if existing else [])
            with home.Store(self.path) as store:
                self.assertEqual(store.data, b"first" if existing else None)

    def test_fsync_failure_after_rename(self):
        self.initialize()
        with home.Store(self.path) as store, patch.object(os, "fsync", side_effect=[None, OSError("test")]):
            with self.assertRaisesRegex(OSError, "durability is unconfirmed"):
                store.publish(b"second")
        self.assertEqual(list(self.parent.iterdir()), [self.path])
        with home.Store(self.path) as store:
            self.assertEqual(store.data, b"second")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
