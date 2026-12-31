#!/usr/bin/env python3
"""Check both personal images before publishing a real archive. Never execute its contents."""
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import unittest
import zipfile

from home_wire import record, snapshot

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import home_store  # noqa: E402
import universal_guest as guest  # noqa: E402
import vm_diff  # noqa: E402


PRIVATE = (b"PRIVATE_DRAFT_COMMENT", b"PRIVATE_REPORT_ARGUMENT", b"PRIVATE_SAVED_FILE")


class ProfilePublish(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="publish personal profile ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.output = self.work / "my archive.pyz"
        self.report = b"# PRIVATE_DRAFT_COMMENT\n" + (root / "configs/user/report.nith").read_bytes()

    def inputs(self):
        return {p: (p.lstat().st_ino, p.lstat().st_ctime_ns) for p in self.work.rglob("*") if p != self.output}

    def build(self, *args, success=False):
        before = self.inputs()
        cmd = [sys.executable, "-B", root / "nixith-vm", "--state", self.work / "state",
               "profile", self.output, *args, "--no-nix"]
        env = dict(os.environ, TMPDIR=str(self.work), PYTHONDONTWRITEBYTECODE="1")
        result = sp.run(cmd, env=env, cwd=root, stdin=sp.DEVNULL, capture_output=True, timeout=180)
        self.assertEqual(self.inputs(), before)
        for marker in (*PRIVATE, b"Traceback"):
            self.assertNotIn(marker, result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0 if success else 1, (result.stderr, result.stdout))
        if success:
            self.assertTrue(stat.S_ISREG(self.output.lstat().st_mode))
        else:
            self.assertFalse(os.path.lexists(self.output))
            self.assertIn(b"report exec: missing or non-executable guest program", result.stderr)
        return result

    def test_missing_package_binary_or_disabled_home_layer_prevents_publication(self):
        config = self.work / "личный профиль.nith"
        for command in (b"pkg:jq/missing", b"/bin/home"):
            with self.subTest(command=command):
                config.write_bytes(self.report.replace(b"pkg:jq/jq", command).replace(b"6 * 7", PRIVATE[1]))
                config.chmod(0o600)
                self.build("--config", config)

    def test_failure_on_the_second_platform_leaves_no_archive(self):
        config = self.work / "x86-only.nith"
        config.write_bytes(self.report.replace(b"pkg:jq/jq", b"/lib/nixith/ld-linux-x86-64.so.2"))
        config.chmod(0o600)
        result = self.build("--config", config)
        self.assertIn(b"aarch64-linux report exec", result.stderr)
        self.assertNotIn(b"x86_64-linux report exec", result.stderr)

    def test_saved_draft_can_use_home_without_publishing_private_data(self):
        store = self.work / "сохранения"
        draft = self.report.replace(b'"pkg:jq/jq", "-n", "6 * 7"', b'"/bin/home", "status"')
        self.assertIn(b'"/bin/home"', draft)
        draft += b'service idle { exec = ["/bin/busybox", "echo", "PRIVATE_REPORT_ARGUMENT"] }\n'
        with home_store.Store(store) as session:
            session.publish(snapshot(record(b"profile.nith", draft), record(b"secret", PRIVATE[2])))
        self.build("--home", store, "--restore", "1", success=True)
        with zipfile.ZipFile(self.output) as archive:
            for item in archive.infolist():
                data = archive.read(item)
                for marker in PRIVATE:
                    self.assertFalse(marker in data or marker in item.filename.encode() or marker in archive.comment,
                                     item.filename)
            for target in guest.TARGETS:
                home = archive.read(f"{target}/home.cpio")
                self.assertTrue(any(name == b"bin/home" and stat.S_ISREG(mode) and mode & stat.S_IXOTH
                                    for name, mode, _, _ in vm_diff.records(home, 0)), target)
                layer = archive.read(f"{target}/profile.cpio")
                locks = [layer[start:end] for name, _, start, end in vm_diff.records(layer, 0)
                         if name == b"etc/nit/available.lock"]
                self.assertEqual(len(locks), 1)
                self.assertEqual(guest.selection(locks[0], target)[2], ["fd", "hello", "jq", "ripgrep", "tree"])


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
