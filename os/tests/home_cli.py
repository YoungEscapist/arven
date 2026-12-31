#!/usr/bin/env python3
"""Exercise the public --home arguments and read-only version check without QEMU."""
import hashlib
import os
from pathlib import Path
import struct
import subprocess as sp
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from tools import home_store, home_wire  # noqa: E402


def payload(name, body=b""):
    return home_wire.MAGIC + struct.pack(">IBHI", 1, 1, len(name), len(body)) + name + body


class HomeCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.store = self.work / "личные файлы"
        self.flags = ("user", "--home", self.store)
        self.command = [sys.executable, root / "preview"]

    def invoke(self, *args, status):
        missing = str(self.work / "not-installed")
        env = dict(os.environ, HOME=str(self.work), PYTHONDONTWRITEBYTECODE="1")
        env.update(dict.fromkeys(("NIXITH_USER", "NIXITH_USER_ARM64", "NIXITH_HOME_X86",
                                  "NIXITH_HOME_ARM", "QEMU", "QEMU_AARCH64"), missing))
        result = sp.run([*self.command, *args], cwd=self.work, env=env, stdin=sp.DEVNULL,
                        stderr=sp.STDOUT, stdout=sp.PIPE, text=True, timeout=15)
        self.assertNotIn("Traceback", result.stdout)
        self.assertEqual(result.returncode, status, result.stdout)
        return result.stdout

    def test_only_with_offline_user_session(self):
        for args in (["--home", self.store], ["lab", "--home", self.store], ["--history"],
                     ["user", "--history"], ["user", "--restore", "1"],
                     [*self.flags, "--restore", "0"], [*self.flags, "--restore", "-1"],
                     [*self.flags, "--network"], [*self.flags, "--export", self.work / "project"],
                     [*self.flags, "--config", "my.nith"], [*self.flags, "--source"],
                     [*self.flags, "--packages", "--network"], [*self.flags, "--live"],
                     [*self.flags, "--nixpkgs", "--network"], [*self.flags, "--rebuild"],
                     [*self.flags, "--nixpkgs", "--save-config", "my.nith"]):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_history_is_architecture_neutral(self):
        for extra in (["--system", "aarch64-linux"], ["--tcg"], ["--memory", "640"],
                      ["--restore", "1"], ["--check"], ["--network"], ["--packages"], ["--nixpkgs"]):
            with self.subTest(extra=extra):
                self.invoke(*self.flags, "--history", *extra, status=2)
        self.assertIn("No saved", self.invoke(*self.flags, "--history", status=0))
        self.assertEqual(list(self.work.iterdir()), [])

    def test_existing_unrelated_directory_is_untouched(self):
        self.store.mkdir(mode=0o700)
        self.assertIn("not a Nixith", self.invoke(*self.flags, "--history", status=1))
        self.assertEqual(list(self.store.iterdir()), [])

    def test_verify_every_generation_without_loading_the_guest(self):
        note = payload("заметка".encode(), b"private note")
        empty = home_wire.MAGIC + bytes(4)
        with home_store.Store(self.store) as session:
            session.publish(note)
            session.publish(empty)
            self.assertIn("already in use", self.invoke(*self.flags, "--history", status=1))
        result = self.invoke(*self.flags, "--history", status=0)
        self.assertIn(f"1\t{len(note)}\t1\tOK", result)
        self.assertIn("2\t12\t0\tOK", result)
        self.assertNotIn("заметка", result)
        self.assertNotIn("private note", result)
        last = self.store / f"00000002-{hashlib.sha256(empty).hexdigest()}.nxh"
        last.write_bytes(b"corrupted")
        before = {p.name: p.read_bytes() for p in self.store.iterdir()}
        result = self.invoke(*self.flags, "--history", status=1)
        self.assertIn(f"1\t{len(note)}\t1\tOK", result)
        self.assertIn("2\t-\t-\tDAMAGED", result)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.store.iterdir()})
        with home_store.Store(self.store, 1) as session:
            self.assertEqual(session.data, note)
            # Even a correct SHA-256 cannot make an invalid path a valid home.
            session.publish(payload(b"../bad"))
            session.publish(empty)
        result = self.invoke(*self.flags, "--history", status=1)
        self.assertEqual(result.count("DAMAGED"), 2)
        self.assertIn("4\t12\t0\tOK", result)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
