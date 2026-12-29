#!/usr/bin/env python3
"""Read just one explicit draft. An archive or session must not gain access to its neighbours."""
import io
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from home_wire import ARM, X86, newc
from tools import home_vm, profile_start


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

    def test_boot_profile_never_uses_saved_files(self):
        opts = SimpleNamespace(boot_profile=self.file, config=None, check=False)
        self.assertEqual(home_vm.session_draft(opts, None), (self.data, True))
        for store in (SimpleNamespace(number=0), SimpleNamespace(number=1)):
            with self.assertRaises(ValueError):
                home_vm.session_draft(opts, store)
        opts.check = True
        with self.assertRaises(ValueError):
            home_vm.session_draft(opts, None)
        opts.check, opts.config = False, self.file
        with self.assertRaises(ValueError):
            home_vm.session_draft(opts, None)
        opts.boot_profile = None
        self.assertEqual(home_vm.session_draft(opts, None), (self.data, False))

    def test_only_the_trusted_console_becomes_executable(self):
        source = self.data + b"# $(touch unexpected) \x24HOME private-boot-example\n"
        for target, tty in ((X86, b"/dev/ttyS0"), (ARM, b"/dev/ttyAMA0")):
            buf = io.BytesIO()
            home_vm.write_draft(buf, source, boot_target=target)
            buf.seek(0)
            self.assertEqual(newc(buf), (b"etc/nixith/user/profile.nith\0",
                                          [stat.S_IFREG | 0o640, 0, 1000, 1], source))
            self.assertEqual(newc(buf)[0], b"TRAILER!!!\0")
            buf.seek(-buf.tell() % 512, io.SEEK_CUR)
            path, fields, script = newc(buf)
            self.assertEqual((path, fields), (b"bin/console\0", [stat.S_IFREG | 0o755, 0, 0, 1]))
            self.assertEqual(script.count(tty), 2)
            self.assertNotIn(b"private-boot-example", script)
            self.assertNotIn(os.fsencode(self.file), script)
            self.assertEqual(script.count(b"/bin/nixith apply"), 1)
            for before in (b"State: started", b'NIT_OFFLINE_ROOT=', b"/etc/nixith/home.seed",
                           b"busybox cmp", b"boot-attempt", b'test "$(id -u)" = 1000'):
                self.assertLess(script.index(before), script.index(b"/bin/nixith apply"))
            self.assertLess(script.index(b"/bin/nixith apply"), script.index(b"NIXITH-TTY"))
            self.assertEqual(newc(buf)[0], b"TRAILER!!!\0")
            self.assertFalse(any(buf.read()))
        with self.assertRaises(ValueError):
            profile_start.console("other")

    def test_only_an_explicit_cli_flag_can_request_activation(self):
        tool = Path(__file__).resolve().parents[1] / "preview"
        env = dict(os.environ, HOME=str(self.work), QEMU="/missing/qemu", QEMU_AARCH64="/missing/arm")
        boot = ["user", "--boot-profile", self.file]
        for flags in (["--boot-profile", self.file], ["uefi", "--boot-profile", self.file],
                      ["user", "--boot-prof", self.file], ["system", "--boot-profile", self.file],
                      [*boot, "--boot-profile", self.file], [*boot, "--config", self.file], [*boot, "--network"], [*boot, "--uefi"],
                      [*boot, "--home", "saved"], [*boot, "--restore", "1"], [*boot, "--history"],
                      [*boot, "--archive", "guest.pyz", "--home", "saved"], [*boot, "--source"],
                      [*boot, "--check"], [*boot, "--rebuild"], [*boot, "--export", "out"]):
            result = sp.run([sys.executable, "-B", tool, *flags], cwd=self.work, stdin=sp.DEVNULL,
                            capture_output=True, timeout=10, env=env)
            self.assertEqual(result.returncode, 2, (flags, result.stderr))
            self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(list(self.work.iterdir()), [self.file])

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
