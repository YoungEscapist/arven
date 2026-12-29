#!/usr/bin/env python3
"""Read just profile.nith from a saved home, without unpacking or starting QEMU."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

from home_wire import record, snapshot
from tools import home_store, home_vm, personal


ROOT = Path(__file__).resolve().parents[1]
NAME = b"profile.nith"
DRAFT = "# Личный черновик\r\n".encode() + (ROOT / "configs/user/profile.nith").read_bytes()
OTHER = (ROOT / "configs/user/report.nith").read_bytes()
FIRST = snapshot(record(b"notes", kind=0), record(b"notes/profile.nith", OTHER),
                 record(NAME, DRAFT), record(b"secret", b"private note\x00\xff"))


def contents(path):
    return {entry.name: (entry.stat().st_ino, entry.read_bytes()) for entry in path.iterdir()}


class ProfileExport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.store = self.work / "личные файлы"
        self.output = self.work / "мой профиль.nith"

    def publish(self, *payloads):
        with home_store.Store(self.store) as session:
            for data in payloads:
                session.publish(data)

    def cli(self, *args, success=False):
        missing = str(self.work / "missing")
        env = dict(PATH="", HOME=str(self.work), TMPDIR=str(self.work), PYTHONDONTWRITEBYTECODE="1",
                   QEMU=missing, QEMU_AARCH64=missing, NIXITH_USER=missing, NIXITH_USER_ARM64=missing)
        result = sp.run([sys.executable, ROOT / "preview", *args], cwd=self.work, env=env,
                        stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT, timeout=15)
        self.assertEqual(result.returncode == 0, success, result.stdout)
        for fragment in (b"Traceback", b"private note", b"packages \"catalog.lock\""):
            self.assertNotIn(fragment, result.stdout)

    def reject(self, output=None, number=None):
        with self.assertRaises((ValueError, OSError, RuntimeError)):
            home_vm.save_config(self.store, number, output or self.output)

    def test_offline_cli_exact_file_latest_and_older(self):
        self.publish(FIRST, snapshot(record(NAME, OTHER)))
        before = contents(self.store)
        earlier = self.work / "previous.nith"
        args = ["user", "--home", self.store]
        self.cli(*args, "--packages", "--save-config", self.output.name, success=True)
        self.cli(*args, "--restore", "1", "--save-config", earlier, success=True)
        for path, data in ((self.output, OTHER), (earlier, DRAFT)):
            info = path.lstat()
            self.assertTrue(stat.S_ISREG(info.st_mode))
            self.assertEqual((stat.S_IMODE(info.st_mode), info.st_uid, info.st_nlink), (0o600, os.getuid(), 1))
            self.assertEqual(home_vm.read_draft(path), data)
        self.assertEqual(set(self.work.iterdir()), {self.store, self.output, earlier})
        self.assertEqual(contents(self.store), before)

    def test_cli_invalid_modes_and_missing_home_leave_no_output(self):
        args = ["user", "--home", self.store, "--save-config", self.output]
        self.cli(*args)
        self.assertEqual(list(self.work.iterdir()), [])
        self.publish(FIRST)
        self.cli("user", "--save-config", self.output)
        self.cli("system", "--home", self.store, "--save-config", self.output)
        for extra in (["--restore", "0"], ["--restore", "2"], ["--history"], ["--check"],
                      ["--config", self.work / "input.nith"], ["--network"], ["--tcg"]):
            with self.subTest(extra=extra):
                self.cli(*args, *extra)
        self.assertEqual(list(self.work.iterdir()), [self.store])

    def test_verify_whole_snapshot_even_after_finding_profile(self):
        entry = record(NAME, DRAFT)
        for number, data in enumerate((
            snapshot(), snapshot(record(b"services.nith", OTHER)),
            snapshot(record(b"notes", kind=0), record(b"notes/profile.nith", OTHER)),
            snapshot(record(NAME, kind=0)), snapshot(entry, entry),
            snapshot(entry, record(b"z/../x")), snapshot(entry, record(b"z", kind=3)),
            snapshot(entry, record(b"z", b"abc"))[:-1], snapshot(entry) + b"x",
        ), 1):
            with self.subTest(number=number):
                self.publish(data)  # Correct outer digest for malformed or incomplete contents.
                self.reject()
                self.assertEqual(list(self.work.iterdir()), [self.store])

    def test_draft_text_limits(self):
        limit = b"#" * (2 << 20)
        for data in (b"", b"   \r\n", b"\xff", b"x\x00y", limit + b"x"):
            with self.subTest(size=len(data)):
                self.publish(snapshot(record(NAME, data)))
                self.reject()
                self.assertFalse(os.path.lexists(self.output))
        self.publish(snapshot(record(NAME, limit)))
        with redirect_stdout(io.StringIO()):
            home_vm.save_config(self.store, None, self.output)
        self.assertEqual(home_vm.read_draft(self.output), limit)

    def test_locked_or_corrupt_latest_is_not_silently_skipped(self):
        self.publish(FIRST, snapshot(record(NAME, OTHER)))
        with home_store.Store(self.store):
            self.reject()
        damaged = next(self.store.glob("00000002-*.nxh"))
        damaged.write_bytes(FIRST)  # Valid snapshot, wrong digest.
        before = contents(self.store)
        self.cli("user", "--home", self.store, "--save-config", self.output)
        self.assertFalse(self.output.exists())
        with redirect_stdout(io.StringIO()):
            home_vm.save_config(self.store, 1, self.output)
        self.assertEqual(self.output.read_bytes(), DRAFT)
        self.assertEqual(contents(self.store), before)

    def test_no_overwrites_symlinks_or_store_pollution(self):
        self.publish(FIRST)
        second = self.work / "second"
        with home_store.Store(second) as store:
            store.publish(snapshot())
        originals = {path: contents(path) for path in (self.store, second)}
        link = self.work / "alias"
        link.symlink_to(self.work)
        dangling = self.work / "dangling.nith"
        dangling.symlink_to(self.work / "absent")
        self.output.write_bytes(b"keep")
        for path in (self.output, dangling, link / "new.nith", self.work / "no-extension",
                     self.store / "new.nith", second / "new.nith"):
            with self.subTest(output=path):
                self.reject(path)
        self.assertEqual(self.output.read_bytes(), b"keep")
        self.assertTrue(dangling.is_symlink())
        self.assertEqual(set(self.work.iterdir()), {self.store, second, self.output, link, dangling})
        for path, before in originals.items():
            self.assertEqual(contents(path), before)

    def test_output_directory_replaced_after_staging(self):
        self.publish(FIRST)
        target, original = self.work / "output", self.work / "moved"
        target.mkdir()
        sync = os.fsync

        def replace_parent(fd):
            sync(fd)
            if stat.S_ISREG(os.fstat(fd).st_mode) and not original.exists():
                target.rename(original)
                target.mkdir()

        with patch.object(os, "fsync", side_effect=replace_parent):
            self.reject(target / self.output.name)
        for directory in (target, original):
            self.assertEqual(list(directory.iterdir()), [])

    def test_concurrent_creator_wins_at_publication(self):
        self.publish(FIRST)
        publish = personal.publish

        def intercept(stage, target):
            self.output.write_bytes(b"keep")
            publish(stage, target)

        with patch.object(personal, "publish", side_effect=intercept):
            self.reject()
        self.assertEqual(self.output.read_bytes(), b"keep")
        self.assertEqual(set(self.work.iterdir()), {self.store, self.output})


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
