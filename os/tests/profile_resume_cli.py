#!/usr/bin/env python3
"""Reject ambiguous or unreviewed home profile activations before QEMU can start."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

from home_wire import record, snapshot
from tools import home_store


root = Path(__file__).resolve().parents[1]
PRIVATE = (b"PRIVATE_COMMENT", b"PRIVATE_ARGUMENT", b"PRIVATE_FILE", b"PRIVATE_NEWER")


class ProfileResumeCLI(unittest.TestCase):
    archive = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="reviewed home ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.store = self.work / "сохранения"
        self.trusted = self.work / "проверенный профиль.nith"
        self.data = (b"# PRIVATE_COMMENT\r\n" + (root / "configs/user/report.nith").read_bytes()
                     .replace(b"6 * 7", b"PRIVATE_ARGUMENT"))
        self.trusted.write_bytes(self.data)
        self.trusted.chmod(0o600)
        with home_store.Store(self.store) as session:
            for draft in (self.data, self.data + b"# PRIVATE_NEWER\n"):
                session.publish(snapshot(record(b"profile.nith", draft), record(b"secret", PRIVATE[2])))

        self.marker = self.work / "qemu-ran"
        fake = self.work / "qemu-system-x86_64"
        fake.write_text('#!/bin/sh\n: > "$HOME/qemu-ran"\nexit 88\n')
        fake.chmod(0o700)
        (self.work / "qemu-system-aarch64").symlink_to(fake)
        self.env = dict(PATH=str(self.work), HOME=str(self.work), TMPDIR=str(self.work),
                        QEMU=str(fake), QEMU_AARCH64=str(fake), PYTHONDONTWRITEBYTECODE="1")
        self.preview = [sys.executable, "-B", root / "preview"]
        self.launchers = [[*self.preview, "user"]]
        if self.archive is not None:
            self.launchers.extend(([*self.preview, "user", "--archive", self.archive],
                                   [sys.executable, "-I", self.archive]))

    def inputs(self):
        return {p: (p.lstat().st_ino, p.lstat().st_ctime_ns) for p in self.work.rglob("*")}

    def reject(self, *args, status=2, commands=None):
        for launcher in commands or self.launchers:
            with self.subTest(launcher=launcher[2:], flags=args):
                before = self.inputs()
                result = sp.run([*launcher, *args], env=self.env, cwd=self.work, stdin=sp.DEVNULL,
                                capture_output=True, timeout=20)
                self.assertFalse(self.marker.exists(), "refused request started QEMU")
                self.assertEqual(self.inputs(), before)
                for marker in (*PRIVATE, b"Traceback", b"NIXITH-PROFILE-APPLIED"):
                    self.assertNotIn(marker, result.stdout + result.stderr)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertTrue(result.stderr)
                self.assertNotIn(b"missing QEMU", result.stderr)

    def options(self, number=1, path=None):
        return ["--home", self.store, "--restore", str(number), "--resume-profile", path or self.trusted]

    def test_explicit_store_generation_and_full_option_are_required(self):
        resume = ["--resume-profile", self.trusted]
        self.reject(*resume)
        self.reject("--restore", "1", *resume)
        self.reject("--home", self.store, *resume)
        self.reject("--home", self.store, "--restore", "1", "--resume-prof", self.trusted)
        self.reject("--home", self.store, "--restore", "1", "--resume-profile")
        for number in (0, -1, "bad"):
            self.reject(*self.options(number))
        self.reject(*self.options(3), status=1)
        self.reject("--home", self.work / "absent", "--restore", "1", *resume, status=1)

    def test_no_other_action_or_repeated_selector(self):
        for flags in (["--resume-profile", self.trusted], ["--home", self.store], ["--restore=1"],
                      ["--config", self.trusted], ["--boot-profile", self.trusted], ["--check"],
                      ["--history"], ["--save-config", self.work / "copy.nith"]):
            self.reject(*self.options(), *flags)
        for flag in ("--source", "--rebuild", "--network", "--live", "--uefi"):
            self.reject(*self.options(), flag, commands=[self.launchers[0]])
        for mode in ([], ["system"], ["arm64"]):
            self.reject(*mode, *self.options(), commands=[self.preview])

    def test_exact_bytes_of_the_requested_generation(self):
        # The trusted file currently matches generation 1 only.
        self.reject(*self.options(2), status=1)
        for draft in (self.data + b"# PRIVATE_NEWER\n", self.data.replace(b"\r\n", b"\n"),
                      self.data[:-1], b"", b"\xff", b"\0", b"x" * ((2 << 20) + 1)):
            with self.subTest(length=len(draft)):
                self.trusted.write_bytes(draft)
                self.reject(*self.options(), status=1)

    def test_even_an_identical_file_must_be_a_trusted_direct_input(self):
        alias = self.work / "alias.nith"
        alias.symlink_to(self.trusted)
        parent = self.work / "parent"
        parent.symlink_to(self.work)
        pipe = self.work / "pipe.nith"
        os.mkfifo(pipe)
        wrong = self.work / "wrong.txt"
        wrong.write_bytes(self.data)
        wrong.chmod(0o600)
        for path in (alias, parent / self.trusted.name, pipe, wrong, self.work / "missing.nith"):
            self.reject(*self.options(path=path), status=1)
        self.trusted.chmod(0o660)
        self.reject(*self.options(), status=1)
        self.trusted.chmod(0o600)
        os.link(self.trusted, self.work / "duplicate")
        self.reject(*self.options(), status=1)

    def test_corruption_after_matching_profile_and_missing_file(self):
        entry = record(b"profile.nith", self.data)
        for data in (snapshot(), snapshot(record(b"profile.nith", kind=0)),
                     snapshot(entry, record(b"secret", PRIVATE[2]))[:-1], snapshot(entry, entry),
                     snapshot(entry) + b"PRIVATE_FILE"):
            with home_store.Store(self.store) as session:
                number = session.publish(data)
            self.reject(*self.options(number), status=1)
        selected = next(self.store.glob("00000001-*.nxh"))
        selected.write_bytes(snapshot(entry))
        self.reject(*self.options(), status=1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--archive", type=Path, help="also test a trusted archive with --resume-profile support")
    args, remaining = parser.parse_known_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    if args.archive is not None:
        ProfileResumeCLI.archive = args.archive.absolute()
    unittest.main(argv=[sys.argv[0], *remaining])
