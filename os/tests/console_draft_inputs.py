#!/usr/bin/env python3
"""Exercise the fixed profile lookup against real anonymous ext4 images."""
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_draft as draft
import personal

TEXT = "# русский текст\r\n".encode() + (ROOT / "configs/user/profile.nith").read_bytes()


class Draft(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.stack = stack
        self.work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/dev/shm")))
        self.user = self.work / "user"
        self.home = self.user / "home"
        self.user.mkdir(mode=0o700)
        self.home.mkdir(mode=0o700)
        self.path = self.home / "profile.nith"

    def image(self, *, uid=1000, home=True, file=True):
        # debugfs writes only synthetic ownership metadata inside our private
        # memfd fixture. The production reader sees a sealed read-only image.
        fd = os.memfd_create("nx-config-fixture", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        self.stack.callback(os.close, fd)
        os.ftruncate(fd, 32 << 20)
        target = f"/proc/self/fd/{fd}"

        def run(*cmd):
            sp.run([*cmd, target], pass_fds=(fd,), stdin=sp.DEVNULL, capture_output=True,
                   check=True, timeout=15)

        run("mkfs.ext4", "-q", "-F", "-d", self.work)
        run("debugfs", "-w", "-R", "set_inode_field /user uid 0")
        if home:
            run("debugfs", "-w", "-R", "set_inode_field /user/home uid 1000")
        if file:
            run("debugfs", "-w", "-R", f"set_inode_field /user/home/profile.nith uid {uid}")
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, draft.console.BOUNDS | fcntl.F_SEAL_WRITE)
        return fd

    def test_exact_bytes_and_limits(self):
        for body in (TEXT, b"#" * personal.MAX):
            self.path.write_bytes(body)
            self.path.chmod(0o600)
            self.assertEqual(draft.read_profile(self.image()), body)
        for body in (TEXT + b"\x1b[0m", b"\x00", b"\xff", b" ", b"", b"#" * (personal.MAX + 1)):
            self.path.write_bytes(body)
            with self.assertRaises(ValueError):
                draft.read_profile(self.image())

    def test_owner_write_permissions_and_links(self):
        self.path.write_bytes(TEXT)
        self.path.chmod(0o600)
        with self.assertRaises(ValueError):
            draft.read_profile(self.image(uid=0))
        self.path.chmod(0o666)
        with self.assertRaises(ValueError):
            draft.read_profile(self.image())
        self.path.chmod(0o600)
        os.link(self.path, self.home / "other")
        with self.assertRaises(ValueError):
            draft.read_profile(self.image())
        self.path.unlink()
        self.path.symlink_to("other")
        with self.assertRaises(ValueError):
            draft.read_profile(self.image(file=False))

    def test_unavailable_or_indirect_home(self):
        with self.assertRaises(ValueError):
            draft.read_profile(self.image(file=False))
        self.path.write_bytes(TEXT)
        self.home.rename(self.user / "elsewhere")
        self.home.symlink_to("elsewhere")
        with self.assertRaises(ValueError):
            draft.read_profile(self.image(home=False, file=False))

    def test_no_external_program(self):
        with patch.object(shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "e2fsprogs"):
                draft.read_profile(-1)

    def test_cli_refusals(self):
        export = ["--save-config", self.work / "draft.nith"]
        base = ["installer", "--tty", "--vm", "test"]
        for args in (["installer"], ["installer", "--tty"], ["apps"], [*base, "--tcg"],
                     [*base, "--upgrade-from", "old"], [*base, "--network"], [*base, "--check"],
                     [*base, "--packages"], [*base, *export]):
            result = sp.run([sys.executable, "-B", ROOT / "preview", *args, *export], cwd=self.work,
                            stdin=sp.DEVNULL, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2, result)
        self.assertFalse((self.work / "draft.nith").exists())

    def test_data_partition_is_read_only(self):
        disk = draft.console.new_disk(self.stack)
        os.pwrite(disk, b"exclude", draft.DATA_START - 7)
        os.pwrite(disk, b"config", draft.DATA_START + 4096)
        os.pwrite(disk, b"exclude", draft.DATA_END)
        fs = draft.filesystem(self.stack, disk)
        self.assertEqual(os.fstat(fs).st_size, draft.DATA_END - draft.DATA_START)
        self.assertEqual(os.pread(fs, 6, 4096), b"config")
        self.assertEqual(os.pread(fs, 7, os.fstat(fs).st_size), b"")
        with self.assertRaises(PermissionError):
            os.pwrite(fs, b"x", 4096)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("run as a normal user")
    unittest.main()
