#!/usr/bin/env python3
"""Check cross image preparation with a pinned local index, without downloads or QEMU."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import cross  # noqa: E402
import image  # noqa: E402
import local_index  # noqa: E402


class CrossInputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="nixith cross ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        source = root / "configs/console"
        trusted = image.catalogue(source / "cross.lock")
        overrides = {name: str(trusted[key]) for name, key in zip(local_index.OVERRIDES, local_index.FILES)}
        overrides["NIXITH_CATALOGS"] = str(self.work / "missing")
        self.enterContext(patch.dict(os.environ, overrides))
        self.config = self.work / "configs/console"
        self.config.mkdir(parents=True)
        for file in ("cross.nith", "cross.lock"):
            shutil.copyfile(source / file, self.config / file)
        shutil.copytree(source / "etc", self.config / "etc")
        self.enterContext(patch.object(image, "source", self.work))
        self.enterContext(patch.object(local_index, "generate", side_effect=AssertionError("unexpected Nix call")))

    def test_explicit_signed_inputs_work_for_both_modes(self):
        selections = []
        for fetch in (False, True):
            entry, arm = cross.prepare(self.work, fetch=fetch)
            self.assertEqual(self.config / "cross.nith", entry)
            self.assertEqual(local_index.lock_id(self.config / "cross.lock"), local_index.lock_id(arm))
            rows = arm.read_text().splitlines()
            self.assertEqual(rows[0].split("\t")[3], "aarch64-linux")
            self.assertEqual([row.split("\t")[0] for row in rows[1:]], ["hello", "ripgrep"])
            selections.append(arm.read_bytes())
        self.assertEqual(*selections)
        self.assertFalse((self.work / "missing").exists())

    def test_modified_unused_native_entry_is_rejected(self):
        lock = self.config / "cross.lock"
        lock.write_text(lock.read_text().replace("tree\t", "tree-extra\t", 1))
        for fetch in (False, True):
            with self.assertRaisesRegex(ValueError, "does not match cross.lock"):
                cross.prepare(self.work, fetch=fetch)
        self.assertFalse((self.work / "arm64.lock").exists())

    def test_reject_profile_with_changed_hostname_before_installation(self):
        entry, arm = cross.prepare(self.work, fetch=False)
        entry.write_text(entry.read_text().replace("nixith-cross", "renamed"))
        with patch.object(image, "install", side_effect=AssertionError("unexpected install")):
            with self.assertRaisesRegex(ValueError, "dedicated cross console"):
                image.build(entry, self.work / "result", self.work / "objects", arm64_lock=arm)
        self.assertFalse((self.work / "result").exists())

    def test_refuse_native_only_build_or_live_mode(self):
        entry, arm = cross.prepare(self.work, fetch=False)
        for flags, message in (({}, "use make cross"), ({"live": True, "arm64_lock": arm}, "dedicated")):
            with self.subTest(flags=flags), self.assertRaisesRegex(ValueError, message):
                image.build(entry, self.work / "result", self.work / "objects", **flags)
        self.assertFalse((self.work / "result").exists())


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("run as a normal user")
    unittest.main()
