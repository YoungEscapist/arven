#!/usr/bin/env python3
"""Check bounded guest input and one-shot project publication without a VM or downloads."""
import hashlib
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from tools import image, personal, vm_export  # noqa: E402


def message(source, lock="a" * 64, graph="b" * 64):
    digest = hashlib.sha256(source).hexdigest()
    header = f"NIXITH-EXPORT-1\t{len(source)}\t{digest}\t{lock}\t{graph}\n"
    return header.encode("ascii") + source + vm_export.DONE


class Export(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.destination = self.work / "личный проект"
        base = root / "configs/console"
        self.src = personal.snapshot(base / "system.nith", self.work / "project")
        self.report = (base / "report.nith").read_bytes()
        sample = self.work / "sample"
        image.run(image.nith, "system", base / "report.nith", sample)
        self.lock = image.sha(sample / "nit.lock")
        self.plan = image.sha(sample / "services/plan")
        self.valid = message(self.report, self.lock, self.plan)

    def save(self, data=None):
        with personal.directory(self.work) as parent:
            return vm_export.save(parent, self.destination, self.work, self.valid if data is None else data)

    def test_missing_shutdown_marker_is_different_from_skipped(self):
        for result in (b"", vm_export.SKIPPED, vm_export.SKIPPED * 2):
            with patch.object(vm_export, "run", return_value=result):
                if result == vm_export.SKIPPED:
                    self.assertEqual(vm_export.launch(None, self.destination, self.work), 0)
                else:
                    with self.assertRaises(ValueError):
                        vm_export.launch(None, self.destination, self.work)
            self.assertFalse(self.destination.exists())

    def test_no_write_permission_rejected_before_launch(self):
        private = self.work / "readonly"
        private.mkdir(mode=0o500)
        with patch.object(vm_export, "run") as process:
            with self.assertRaisesRegex(ValueError, "cannot create"):
                vm_export.launch(None, private / "new", self.work)
            process.assert_not_called()

    def test_strict_length_digest_and_shutdown(self):
        sample = self.valid
        for data in (b"", b"\n", sample[:20], sample[:-1], sample + b"X", sample + sample,
                     sample.replace(b"NIXITH-EXPORT-1", b"NIXITH-EXPORT-0"),
                     sample.replace(b"\t" + str(len(self.report)).encode(), b"\t01", 1),
                     sample.replace(b"console", b"confuse", 1),
                     sample.replace(self.lock.encode(), b"A" * 64),
                     message(b""), message(b"X" * (personal.MAX + 1))):
            with self.subTest(length=len(data)):
                with self.assertRaises(ValueError):
                    self.save(data)
                self.assertFalse(self.destination.exists())
        self.assertEqual(self.src.read_bytes(), (root / "configs/console/system.nith").read_bytes())

    def test_binary_bound_and_fragmented_input(self):
        payload = b"q" * personal.MAX
        data = message(payload)
        with patch("socket.socket") as socket:
            stream = socket.return_value
            stream.recv.side_effect = [data[:18], data[18:137], data[137:246], data[246:], b""]
            self.assertEqual(vm_export.unpack(vm_export.receive(stream))[0], payload)
            stream.recv.side_effect = [b"a" * 65536] * 33
            with self.assertRaisesRegex(ValueError, "exceeds"):
                vm_export.receive(stream)

    def test_cannot_export_for_another_platform(self):
        for target, data in (("aarch64-linux", self.valid),
                             ("x86_64-linux", message((root / "configs/arm64/report.nith").read_bytes()))):
            with self.subTest(target=target), personal.directory(self.work) as parent:
                with self.assertRaisesRegex(ValueError, "expected " + target):
                    vm_export.save(parent, self.destination, self.work, data, target=target)
            self.assertFalse(self.destination.exists())
            self.assertFalse((self.work / "config").exists())

    def test_host_compares_service_plan(self):
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.save(message(self.report, self.lock, "f" * 64))
        self.assertFalse(self.destination.exists())

    def test_host_compares_lock(self):
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.save(message(self.report, "c" * 64, self.plan))
        self.assertFalse(self.destination.exists())

    def test_guest_cannot_include_other_host_inputs(self):
        for source in (self.report + b'\nimport "extra.nith"\n',
                       self.report.replace(b'"catalog.lock"', b'"other.lock"')):
            with self.assertRaises(sp.CalledProcessError):
                self.save(message(source, self.lock, self.plan))
            self.assertFalse(self.destination.exists())

    def test_competing_directory_and_symlink_are_untouched(self):
        self.assertEqual(vm_export.prepare(self.destination), self.destination)
        self.destination.mkdir()
        inode = self.destination.stat().st_ino
        with self.assertRaises(FileExistsError):
            self.save()
        self.assertEqual(self.destination.stat().st_ino, inode)
        self.assertEqual(list(self.destination.iterdir()), [])
        occupied = self.work / "alias"
        occupied.symlink_to(self.work / "absent")
        for path in (self.destination, occupied, self.work / "absent" / "new"):
            with self.assertRaises(ValueError):
                vm_export.prepare(path)
        self.assertTrue(occupied.is_symlink())
        self.assertFalse((self.work / "absent").exists())

    def test_fault_before_and_after_publication(self):
        with patch.object(vm_export, "sync", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.save()
        self.assertFalse(self.destination.exists())
        with (tempfile.TemporaryDirectory(dir=self.work) as tmp,
              patch.object(vm_export, "sync"), patch.object(os, "fsync", side_effect=OSError("media"))):
            personal.snapshot(self.src, Path(tmp) / "project")
            with personal.directory(self.work) as parent, self.assertRaisesRegex(OSError, "was published"):
                vm_export.save(parent, self.destination, Path(tmp), self.valid)
        self.assertEqual((self.destination / "system.nith").read_bytes(), self.report)

    def test_only_seven_inputs_with_private_modes(self):
        (self.src.parent / "unrelated").write_bytes(b"not part of this project")
        result = self.save()
        self.assertEqual(result.read_bytes(), self.report)
        files = {str(p.relative_to(self.destination)) for p in self.destination.rglob("*") if p.is_file()}
        self.assertEqual(files, {"system.nith", "catalog.lock", *("etc/" + name for name in personal.ETC)})
        for item in (self.destination, *self.destination.rglob("*")):
            self.assertEqual(stat.S_IMODE(item.stat().st_mode), 0o700 if item.is_dir() else 0o600)


if __name__ == "__main__":
    if not os.getuid():
        raise SystemExit("use a regular user")
    unittest.main()
