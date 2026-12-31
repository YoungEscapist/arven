#!/usr/bin/env python3
"""Exercise the additive offline package layer on two existing Linux 7.4.0 user images."""
from copy import deepcopy
import hashlib
import mmap
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import arm64_runtime as arm  # noqa: E402
import image  # noqa: E402
import user_pool as pool  # noqa: E402
import vm_diff  # noqa: E402


X86 = "x86_64-linux"
IMAGES = {X86: Path(os.environ.get("NIXITH_USER", root / "build/user")).absolute(),
          arm.TARGET: Path(os.environ.get("NIXITH_USER_ARM64", root / "build/user-arm64")).absolute()}


class UserPool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.images = {X86: image.validate(IMAGES[X86]), arm.TARGET: arm.validate(
            IMAGES[arm.TARGET], saved=True, user=True)}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="user pool ")
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.work = self.temp / "work"
        self.layer = self.temp / "layer"
        self.work.mkdir(mode=0o700)
        self.layer.mkdir()

    def check_target(self, target):
        base, info = IMAGES[target], self.images[target]
        work, layer = self.work / target, self.layer / target
        work.mkdir(mode=0o700)
        (layer / "etc").mkdir(parents=True)
        other = layer / "etc/keep"
        other.write_bytes(b"untouched")
        added = pool.stage(work, base, info, layer, target)
        self.assertEqual(other.read_bytes(), b"untouched")
        self.assertEqual({p.name for p in layer.iterdir()}, {"nix", "etc"})
        self.assertEqual({p.name for p in (layer / "etc").iterdir()}, {"keep", "nit"})
        media = layer / "etc/nit"
        self.assertEqual({p.name for p in media.iterdir()}, {"available.lock", "metadata", "managed", "archives"})
        self.assertEqual((media / "managed").read_bytes(), b"")
        self.assertEqual(list((media / "archives").rglob("*")), [media / "archives/nar"])
        self.assertTrue((media / "archives/nar").is_dir())
        available = media / "available.lock"
        rows = available.read_text().splitlines()
        self.assertEqual(rows[0].split("\t")[3], target)
        self.assertEqual([row.split("\t")[0] for row in rows[1:]], ["fd", "hello", "jq", "ripgrep", "tree"])
        self.assertTrue(set((base / "nit.lock").read_text().splitlines()[1:]) <= set(rows[1:]))
        # Resolve the selected paths independently from the layer contents.
        check = work / "check"
        check.mkdir()
        args = image.selection(available, check, target=target)
        args[1] = media / "metadata"
        closure = {line.split("\t")[0] for line in image.run(image.nit_cli, "closure", *args).splitlines()}
        old = {b"profiles/1/paths": None}
        vm_diff.contents(base, info, collect=old)
        initial = set(old[b"profiles/1/paths"].decode().splitlines())
        self.assertLess(initial, closure)
        new = {"/nix/store/" + p.name for p in (layer / "nix/store").iterdir()}
        self.assertEqual(new, closure - initial)
        self.assertEqual(added, len(new))
        self.assertEqual({file.name for file in (media / "metadata").iterdir()},
                         {Path(path).name.split("-", 1)[0] + ".narinfo" for path in closure})
        for row in rows[1:]:
            name, _, store_path = row.split("\t")
            if name in ("fd", "jq", "tree"):
                program = layer / store_path.lstrip("/") / "bin" / name
                self.assertTrue(stat.S_ISREG(program.lstat().st_mode) and os.access(program, os.X_OK))
                with program.open("rb") as stream:
                    header = stream.read(20)
                self.assertEqual(header[:6], b"\x7fELF\x02\x01")
                self.assertEqual(int.from_bytes(header[18:20], "little"), 183 if target == arm.TARGET else 62)

    def test_signed_closures_for_both_user_images(self):
        for target in IMAGES:
            with self.subTest(target=target):
                self.check_target(target)

    def test_wrong_profile_or_architecture(self):
        info = self.images[X86]
        for change in (dict(kernel="7.4.0-other"), dict(console_uid=0), dict(objects={}),
                       dict(system=dict(info["system"], hostname="other")), dict(target=arm.TARGET)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                pool.stage(self.work, IMAGES[X86], dict(info, **change), self.layer, X86)
        with self.assertRaises(ValueError):
            pool.stage(self.work, IMAGES[X86], info, self.layer, arm.TARGET)
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertEqual(list(self.layer.iterdir()), [])

    def test_existing_paths_and_aliases_prevent_any_output(self):
        for name in ("nix", "etc", "etc/nit"):
            for kind in ("link", "file"):
                with self.subTest(name=name, kind=kind):
                    path = self.layer / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if kind == "link":
                        path.symlink_to(self.work)
                    else:
                        path.write_bytes(b"keep")
                    with self.assertRaises(ValueError):
                        pool.stage(self.work, IMAGES[X86], self.images[X86], self.layer, X86)
                    self.assertEqual(list(self.work.iterdir()), [])
                    if kind == "link":
                        self.assertEqual(path.readlink(), self.work)
                    else:
                        self.assertEqual(path.read_bytes(), b"keep")
                    path.unlink()

    def test_symlink_and_fifo_are_not_boot_files(self):
        base = self.temp / "input"
        base.mkdir()
        (base / "nit.lock").write_bytes((IMAGES[X86] / "nit.lock").read_bytes())
        archive = base / "initrd"
        archive.symlink_to(IMAGES[X86] / "initrd")
        with self.assertRaises(ValueError):
            pool.stage(self.work, base, self.images[X86], self.layer, X86)
        archive.unlink()
        os.mkfifo(archive)
        with self.assertRaises(ValueError):
            pool.stage(self.work, base, self.images[X86], self.layer, X86)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_input_mode_cannot_turn_guest_symlink_into_a_host_read(self):
        expected, guest = self.temp / "expected", self.temp / "guest"
        for folder in (expected, guest):
            (folder / "etc").mkdir(parents=True)
        (expected / "profile").symlink_to("profiles/1")
        (guest / "profile").write_bytes(b"profiles/1")
        cpio = self.temp / "bad.cpio"
        image.cpio(guest, cpio)
        with patch.object(image, "sha", side_effect=AssertionError("followed a guest symlink")):
            with self.assertRaisesRegex(ValueError, "mode differs"):
                pool.check_tree(cpio.read_bytes(), expected)

    def change_member(self, name):
        # Recompute the ordinary container hashes so the independent comparison
        # of its bytes with the signed package inputs must catch this edit.
        info = deepcopy(self.images[X86])
        base = self.temp / "changed"
        base.mkdir()
        for filename in ("initrd", "nit.lock"):
            shutil.copyfile(IMAGES[X86] / filename, base / filename)
        with (base / "initrd").open("r+b") as f, mmap.mmap(f.fileno(), 0) as data:
            changed = False
            for path, mode, start, end in vm_diff.records(data, 0):
                if path == name:
                    self.assertTrue(stat.S_ISREG(mode) and start < end)
                    data[start] ^= 1
                    changed = True
                if path is None:
                    with memoryview(data)[:end] as part:
                        info["objects"]["packages"] = hashlib.sha256(part).hexdigest()
                    break
            self.assertTrue(changed)
            info["initrd"] = hashlib.sha256(data).hexdigest()
        return base, info

    def test_corrupted_guest_catalogue_is_rejected_before_staging(self):
        base, info = self.change_member(b"etc/nit/index.sig")
        with patch.object(image, "stage_medium", side_effect=AssertionError("unverified catalogue")):
            with self.assertRaisesRegex(ValueError, "inconsistent signed catalogue"):
                pool.stage(self.work, base, info, self.layer, X86)
        self.assertEqual(list(self.layer.iterdir()), [])

    def test_corrupted_existing_binary_cannot_share_a_store_path(self):
        row = (IMAGES[X86] / "nit.lock").read_bytes().splitlines()[1].split(b"\t")
        self.assertEqual(row[0], b"hello")
        base, info = self.change_member(row[2].lstrip(b"/") + b"/bin/hello")
        with self.assertRaisesRegex(ValueError, "differs from the signed inputs"):
            pool.stage(self.work, base, info, self.layer, X86)
        self.assertEqual(list(self.layer.iterdir()), [])


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    os.umask(0o022)
    unittest.main()
