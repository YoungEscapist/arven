#!/usr/bin/env python3
"""Exercise offline image comparisons without relying on QEMU or Nix."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import image  # noqa: E402
import vm_diff  # noqa: E402


class Layers(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.work = Path(tree.name)

    def fake(self, name, service=b"private command", etc=b"private value"):
        directory = self.work / name
        directory.mkdir()
        hashes = {}
        chunks = []
        for part in image.parts:
            content = directory / part
            content.mkdir()
            if part == "packages":
                # A lookalike pathname in another layer must not be used.
                (content / "etc/nixith/services").mkdir(parents=True)
                (content / "etc/nixith/services/other").symlink_to("/host-file")
                (content / "sample").write_bytes(b"070701" + bytes(32))
            if part == "services":
                (content / "etc/nixith/services").mkdir(parents=True)
                (content / "etc/nixith/services/test").write_bytes(service)
                (content / "etc/nixith/source").mkdir()
                (content / "etc/nixith/source/system.nith").write_bytes(b"not emitted")
            if part == "etc":
                (content / "etc").mkdir()
                (content / "etc/hosts").write_bytes(etc)
            archive = directory / (part + ".cpio")
            image.cpio(content, archive)
            hashes[part] = image.sha(archive)
            chunks.append(archive.read_bytes())
        (directory / "initrd").write_bytes(b"".join(chunks))
        return directory, {"objects": hashes, "kernel": "7.4.0", "system": {
            "init": "dinit", "hostname": "test", "desktop": "console"}}

    def test_same_version_rebuild_is_visible(self):
        old = self.work / "old"
        new = self.work / "new"
        old.mkdir()
        new.mkdir()
        first = (root / "configs/console/apps.lock").read_text()
        (old / "nit.lock").write_text(first)
        name, version, path = first.splitlines()[1].split("\t")
        other = str(Path(path).with_name("0" * 32 + Path(path).name[32:]))
        self.assertNotEqual(path, other)
        (new / "nit.lock").write_text(first.replace(path, other))
        self.assertEqual(list(vm_diff.package_changes(old, new)),
                         [f"~ {name} {version} (store path changed)"])
        self.assertEqual(list(vm_diff.package_changes(old, old)), [])
        self.assertEqual(list(vm_diff.package_changes(None, old)),
                         ["+ hello 2.12.3", "+ ripgrep 15.2.0"])
        (new / "nit.lock").write_text(first.replace(version, "3.0", 1))
        self.assertEqual(list(vm_diff.package_changes(old, new)),
                         [f"- {name} {version}", f"+ {name} 3.0"])
        (new / "nit.lock").write_text(first + first.splitlines()[1] + "\n")
        with self.assertRaisesRegex(ValueError, "duplicate saved package"):
            list(vm_diff.package_changes(old, new))

    def test_only_names_leave_an_image(self):
        a = self.fake("a")
        b = self.fake("b", b"secret arguments", b"secret contents")
        self.assertEqual(vm_diff.details(*a, *b),
                         ["Files", "  ~ etc/hosts", "Service definitions", "  ~ test"])
        self.assertEqual(vm_diff.details(*b, *b), [])
        b[1]["system"]["init"] = "ninit"
        self.assertIn("init  dinit -> ninit", vm_diff.details(*a, *b))

    def test_invalid_images(self):
        directory, meta = self.fake("sample")
        data = (directory / "initrd").read_bytes()
        hashes = meta["objects"]
        for bad in (b"", data[:-1], data + b"extra", b"070702" + data[6:],
                    data[:94] + b"ffffffff" + data[102:],
                    data[:54] + b"ffffffff" + data[62:],
                    data.replace(b"etc/hosts\0", b"../secret\0", 1),
                    data.replace(b"private command", b"edited command!", 1)):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                vm_diff.read_layers(bad, hashes)
        with self.assertRaisesRegex(ValueError, "does not match"):
            vm_diff.read_layers(data, {**hashes, "etc": "0" * 64})

    def test_symlink_and_duplicate_service_rejected(self):
        directory, meta = self.fake("sample")
        base = directory / "services/etc/nixith/services"
        link = base / "link"
        link.symlink_to(directory / "initrd")
        with self.assertRaisesRegex(ValueError, "invalid service"):
            self.repack(directory, meta, False)
        link.unlink()
        (base / "same").write_text("different")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.repack(directory, meta, True)

    def repack(self, directory, meta, duplicate):
        archive = directory / "services.cpio"
        archive.unlink()
        image.cpio(directory / "services", archive)
        if duplicate:
            archive.write_bytes(archive.read_bytes().replace(b"services/same\0", b"services/test\0"))
        chunks = [(directory / (part + ".cpio")).read_bytes() for part in image.parts]
        meta["objects"]["services"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        vm_diff.read_layers(b"".join(chunks), meta["objects"])


if __name__ == "__main__":
    unittest.main()
