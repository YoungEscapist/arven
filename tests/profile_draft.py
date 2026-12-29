#!/usr/bin/env python3
"""Read just one explicit draft. An archive or session must not gain access to its neighbours."""
import io
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from home_wire import newc
from tools import home_vm


class Draft(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.file = self.work / "личный профиль.nith"
        self.data = b"# comments\r\n" + 'packages "catalog.lock" "native" [hello]\n'.encode()
        self.file.write_bytes(self.data)
        self.file.chmod(0o600)

    def test_only_the_supplied_file_is_sent(self):
        (self.work / "catalog.lock").write_text("never copy")
        self.assertIsNone(home_vm.read_draft(None))
        self.assertEqual(home_vm.read_draft(self.file, SimpleNamespace(number=0)), self.data)
        with self.assertRaises(ValueError):
            home_vm.read_draft(self.file, SimpleNamespace(number=1))
        buf = io.BytesIO()
        home_vm.write_draft(buf, home_vm.read_draft(self.file))
        self.assertEqual(buf.tell() % 512, 0)
        buf.seek(0)
        self.assertEqual(newc(buf), (b"etc/nixith/user/profile.nith\0",
                                     [stat.S_IFREG | 0o640, 0, 1000, 1], self.data))
        self.assertEqual(newc(buf)[0], b"TRAILER!!!\0")
        self.assertFalse(any(buf.read()))

    def test_reject_links_other_files_and_permissions(self):
        link = self.work / "link.nith"
        link.symlink_to(self.file)
        parent = self.work / "parent"
        parent.symlink_to(self.work)
        fifo = self.work / "pipe.nith"
        os.mkfifo(fifo)
        other = self.work / "profile"
        other.write_bytes(self.data)
        for path in (link, parent / self.file.name, fifo, other, self.work / ".." / self.work.name / self.file.name):
            with self.subTest(path=path), self.assertRaises(ValueError):
                home_vm.read_draft(path)
        self.file.chmod(0o660)
        with self.assertRaises(ValueError):
            home_vm.read_draft(self.file)
        self.file.chmod(0o600)
        os.link(self.file, self.work / "duplicate")
        with self.assertRaises(ValueError):
            home_vm.read_draft(self.file)

    def test_bounds_and_text(self):
        exact = b"#" * (2 << 20)
        self.file.write_bytes(exact)
        self.assertEqual(home_vm.read_draft(self.file), exact)
        for data in (b"", b"  \t\n", b"a\0b", b"\xff", exact + b"#"):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                self.file.write_bytes(data)
                home_vm.read_draft(self.file)

    def test_refuse_substitution_even_with_identical_bytes(self):
        original = os.open

        def replaced(path, flags, *args, **kwargs):
            if path == self.file.name:
                self.file.rename(self.work / "old")
                self.file.write_bytes(self.data)
            return original(path, flags, *args, **kwargs)

        with patch.object(os, "open", replaced), self.assertRaises(ValueError):
            home_vm.read_draft(self.file)


if __name__ == "__main__":
    unittest.main()
