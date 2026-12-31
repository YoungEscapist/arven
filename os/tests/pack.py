#!/usr/bin/env python3
"""Exercise atomic publication and validation of packed generations without QEMU."""
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import image  # noqa: E402
import home_store  # noqa: E402
import saved_guest  # noqa: E402
import vm_pack  # noqa: E402
import vm_store  # noqa: E402


class Pack(unittest.TestCase):
    def test_never_publish_an_archive_inside_a_user_home_store(self):
        store = self.work / "home"
        with home_store.Store(store) as session:
            session.publish(b"private")
        before = {p.name: p.read_bytes() for p in store.iterdir()}
        with self.assertRaisesRegex(ValueError, "home store"):
            vm_pack.destination(self.state, store / "unrelated.pyz")
        with self.assertRaisesRegex(ValueError, "home store"):
            vm_pack.archive(self.state, store / "test.pyz", lambda path: self.fail("unexpected write"))
        self.assertEqual({p.name: p.read_bytes() for p in store.iterdir()}, before)
        (self.out / "format").write_bytes(b"X" * len(home_store.FORMAT))
        self.assertEqual(vm_pack.destination(self.state, self.file), self.file)

    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.enterContext(redirect_stdout(io.StringIO()))
        self.work = Path(tree.name)
        self.out = self.work / "out"
        self.out.mkdir()
        self.file = self.out / "test.pyz"
        self.state = self.work / "history"
        self.state.mkdir(mode=0o700)
        stage = self.work / "sample"
        stage.mkdir()
        kernel = bytearray(1024)
        kernel[0x202:0x206] = b"HdrS"
        kernel[0x20e:0x210] = (0x50).to_bytes(2, "little")
        kernel[0x250:0x256] = b"7.4.0 "
        (stage / "bzImage").write_bytes(kernel)
        (stage / "nit.lock").write_text("only for this test")
        layer = self.work / "layer"
        layer.mkdir()
        image.cpio(layer, self.work / "part")
        part = self.work / "part"
        (stage / "initrd").write_bytes(part.read_bytes() * len(image.parts))
        objects = {name: image.sha(part) for name in image.parts}
        objects["kernel"] = image.sha(stage / "bzImage")
        self.info = {"format": "nixith-generation-1", "kernel": "7.4.0", "objects": objects,
                     "system": {"init": "dinit", "hostname": "personal", "desktop": "console"},
                     "lock": image.sha(stage / "nit.lock"), "initrd": image.sha(stage / "initrd")}
        (stage / "generation.json").write_text(json.dumps(self.info))
        self.digest = image.sha(stage / "generation.json")
        self.src = self.state / self.digest
        stage.rename(self.src)
        self.history = vm_store.empty()
        self.history["entries"].append({"source": "/missing/private.nith", "digest": self.digest})
        vm_store.select(self.state, self.history, 1)
        self.history = vm_store.load(self.state)

    def publish(self, file=None):
        vm_pack.publish(self.state, self.history, None, file or self.file)

    def test_exact_files_determinism_and_header(self):
        (self.src / "other-private").write_text("excluded")
        self.publish()
        second = self.out / "another"
        self.publish(second)
        self.assertEqual(self.file.read_bytes(), second.read_bytes())
        self.assertNotIn(b"/missing/private.nith", self.file.read_bytes())
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o700)
        with ExitStack() as stack:
            meta, digest, _, _ = saved_guest.load(self.file, stack)
            self.assertEqual((meta, digest), (self.info, self.digest))
        with zipfile.ZipFile(second, "a") as out:
            out.comment = saved_guest.PREFIX + b"0" * 64
        with ExitStack() as stack, self.assertRaisesRegex(ValueError, "manifest changed"):
            saved_guest.load(second, stack)

    def test_reject_extra_member(self):
        self.publish()
        with zipfile.ZipFile(self.file, "a") as out:
            out.writestr("other", b"unrelated")
        with ExitStack() as stack, self.assertRaisesRegex(ValueError, "unexpected files"):
            saved_guest.load(self.file, stack)

    def test_no_writes_in_history(self):
        alias = self.work / "alias"
        alias.symlink_to(self.state)
        for directory in (self.state, self.src, alias / self.digest):
            with self.subTest(directory=directory), self.assertRaisesRegex(ValueError, "outside"):
                self.publish(directory / "intruder")
            self.assertFalse((directory / "intruder").exists())

    def test_never_overwrite_racing_output(self):
        publish = image.publish

        def race(staged, output):
            self.file.write_bytes(b"first")
            publish(staged, output)
        with patch.object(image, "publish", side_effect=race), self.assertRaises(FileExistsError):
            self.publish()
        self.assertEqual(self.file.read_bytes(), b"first")
        self.assertEqual(list(self.out.iterdir()), [self.file])

    def test_failure_does_not_leave_private_data(self):
        for fault in ("write", "fsync"):
            function = vm_pack if fault == "write" else os
            with self.subTest(fault=fault), patch.object(function, fault, side_effect=OSError("interrupted")), \
                    self.assertRaisesRegex(OSError, "interrupted"):
                self.publish()
            self.assertEqual(list(self.out.iterdir()), [])

    def test_moved_destination_not_used(self):
        encoder = vm_pack.encode

        def rename(*args):
            encoder(*args)
            self.out.rename(self.work / "renamed")
            self.out.mkdir()
        with patch.object(vm_pack, "encode", side_effect=rename), self.assertRaisesRegex(ValueError, "changed"):
            self.publish()
        for folder in (self.out, self.work / "renamed"):
            self.assertEqual(list(folder.iterdir()), [])

    def test_redirected_parent_cannot_put_archive_in_history(self):
        # Switch an intermediate symlink after the initial spelling check.
        base = self.work / "parent"
        base.symlink_to(self.work)
        inside = self.state / "out"
        inside.mkdir()
        original = vm_pack.vm_diff.contents

        def swapped(*args):
            base.unlink()
            base.symlink_to(self.state)
            return original(*args)

        with patch.object(vm_pack.vm_diff, "contents", side_effect=swapped), \
                patch.object(vm_pack, "encode", side_effect=AssertionError("unexpected archive")), \
                self.assertRaisesRegex(ValueError, "outside"):
            self.publish(base / "out/copy.pyz")
        self.assertEqual(list(inside.iterdir()), [])

    def test_corrupted_launcher_module_not_published(self):
        writer = vm_pack.write
        wrong = self.work / "changed"
        wrong.write_text("changed")
        for member in vm_pack.PROGRAMS:
            def replace(archive, name, path):
                writer(archive, name, wrong if name == member else path)

            with self.subTest(name=member), patch.object(vm_pack, "write", side_effect=replace), \
                    self.assertRaisesRegex(ValueError, "VM launcher changed"):
                self.publish()
            self.assertEqual(list(self.out.iterdir()), [])

    def test_copied_bytes_must_match_history(self):
        encoder = vm_pack.encode
        for name in vm_pack.PAYLOAD:
            member = self.src / name
            original = member.read_bytes()

            def change(*args):
                member.write_bytes(original + b" ")
                try:
                    encoder(*args)
                finally:
                    member.write_bytes(original)
            with self.subTest(name=name), patch.object(vm_pack, "encode", side_effect=change), \
                    self.assertRaises(ValueError):
                self.publish()
            self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
