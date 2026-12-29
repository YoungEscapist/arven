#!/usr/bin/env python3
"""Verify the optional home transport in temporary, dual-architecture archives."""
from contextlib import ExitStack
import fcntl
import json
import os
import stat
import struct
import subprocess as sp
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import universal as fixtures
from universal import X86, arm, builder, guest, image, vm_diff


ARM = arm.TARGET
PRIVATE = b"private note outside the portable archive"
SNAPSHOT = b"NXHOME1\n" + struct.pack(">IBHI", 1, 1, 4, len(PRIVATE)) + b"note" + PRIVATE
EMPTY = SimpleNamespace(number=0, data=None)


class HomeArchive(unittest.TestCase):
    # Reuse the small, synthetic Linux images, without inheriting the base tests.
    generation = fixtures.Universal.generation
    user_profiles = fixtures.Universal.user_profiles
    publish = fixtures.Universal.publish

    def setUp(self):
        fixtures.Universal.setUp(self)
        self.user_profiles()
        self.layers = {}
        for target, name in guest.TARGETS.items():
            base = self.folders[target]
            layer = self.layers[target] = self.work / ("layer-" + target)
            layer.mkdir()
            kernel = base / name
            if target == ARM:
                # A different valid ARM Image is selected only with the transport.
                kernel = layer / "Image"
                kernel.write_bytes((base / name).read_bytes()[:-1] + b"H")
            tree = layer / "tree"
            tree.mkdir()
            (tree / "client").write_text(target)
            image.cpio(tree, layer / "home.cpio")
            info = dict(format="nixith-home-layer-1", target=target, base=image.sha(base / "initrd"),
                        kernel=image.sha(kernel), layer=image.sha(layer / "home.cpio"))
            (layer / "manifest.json").write_text(json.dumps(info))
            # Deliberately leave unrelated inputs next to the files being packed.
            (layer / "home.seed").write_bytes(SNAPSHOT)
            (tree / "draft.nith").write_bytes(PRIVATE)
        # Both layer folders have all filenames, even if they get swapped.
        (self.layers[X86] / "Image").write_bytes((self.layers[ARM] / "Image").read_bytes())

    def test_base_user_is_separate_and_has_no_home_transport(self):
        self.publish(user=True)
        with zipfile.ZipFile(self.path) as archive:
            self.assertTrue(archive.comment.startswith(guest.USER))
            self.assertTrue(set(guest.HOME_PROGRAMS).isdisjoint(archive.namelist()))
        for target in guest.TARGETS:
            with ExitStack() as stack, self.assertRaises(ValueError):
                guest.load(self.path, stack, target, store=EMPTY)
        with zipfile.ZipFile(self.path, "a") as archive:
            archive.comment = guest.HOME + archive.comment.removeprefix(guest.USER)
            with self.assertRaises(ValueError):
                guest.inspect(archive)

    def test_private_input_is_only_in_the_selected_sealed_initrd(self):
        self.publish(user=True, home=self.layers)
        before = self.path.read_bytes()
        with zipfile.ZipFile(self.path) as archive:
            self.assertEqual(set(archive.namelist()), set(guest.HOME_LIMITS))
            self.assertTrue(archive.comment.startswith(guest.HOME))
            meta = guest.inspect(archive)
            for name in archive.namelist():
                self.assertNotIn(PRIVATE, archive.read(name))
                self.assertNotIn("seed", name)
        for target, name in guest.TARGETS.items():
            base = self.folders[target]
            layer = self.layers[target]
            for store in (None, EMPTY, SimpleNamespace(number=23, data=SNAPSHOT)):
                with self.subTest(target=target, store=store), ExitStack() as stack:
                    info, fds, files = guest.load(self.path, stack, target, store=store)
                    self.assertEqual(info, meta[target])
                    for fd in fds:
                        self.assertFalse(os.get_inheritable(fd))
                        seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
                        self.assertEqual(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & seals, seals)
                    kernel, ramdisk = (file.read_bytes() for file in files)
                    selected = layer if store is not None and target == ARM else base
                    self.assertEqual(kernel, (selected / name).read_bytes())
                    prefix = (base / "initrd").read_bytes()
                    if store is None:
                        self.assertEqual(ramdisk, prefix)
                    else:
                        prefix += (layer / "home.cpio").read_bytes()
                        self.assertTrue(ramdisk.startswith(prefix))
                        seed, trailer = vm_diff.records(ramdisk, len(prefix))
                        path, mode, start, end = seed
                        self.assertEqual((path, mode), (b"etc/nixith/home.seed", stat.S_IFREG | 0o440))
                        self.assertEqual(ramdisk[start:end], struct.pack(">Q", store.number) + (store.data or b""))
                        self.assertEqual(trailer, (None, 0, len(ramdisk), len(ramdisk)))
                self.assertFalse(any(path.exists() for path in files))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn(PRIVATE, before)

    def test_check_runs_from_an_empty_directory_without_a_vm_or_store(self):
        self.publish(user=True, home=self.layers)
        cwd = self.work / "recipient"
        cwd.mkdir()
        result = sp.run([sys.executable, "-I", self.path, "--check", "--home", "new home"],
                        env={"PATH": "", "HOME": str(cwd), "TMPDIR": str(cwd)}, cwd=cwd,
                        text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        for target in guest.TARGETS:
            self.assertIn(target, result.stdout)
        self.assertEqual(list(cwd.iterdir()), [])

    def test_invalid_store_is_not_appended_to_either_image(self):
        self.publish(user=True, home=self.layers)
        for target in guest.TARGETS:
            for store in (SimpleNamespace(number=0, data=SNAPSHOT), SimpleNamespace(number=1, data=b"bad")):
                with self.subTest(target=target, store=store), ExitStack() as stack, self.assertRaises(ValueError):
                    guest.load(self.path, stack, target, store=store)

    def test_packing_catches_changed_transport_files_before_publication(self):
        original = builder.write
        wrong = self.work / "wrong"
        wrong.write_bytes(b"changed")
        for member in sorted(guest.HOME_LIMITS.keys() - guest.LIMITS.keys()):
            def substitute(archive, name, path):
                original(archive, name, wrong if member == name else path)

            with self.subTest(member=member), patch.object(builder, "write", side_effect=substitute), \
                    self.assertRaises(ValueError):
                self.publish(user=True, home=self.layers)
            self.assertFalse(self.path.exists())

    def test_require_exact_target_pair_and_profile(self):
        for modes in (dict(home=self.layers), dict(home=self.layers, lab=True, user=True),
                      dict(home={X86: self.layers[X86]}, user=True),
                      dict(home={**self.layers, "other": self.layers[ARM]}, user=True),
                      dict(home={X86: self.layers[ARM], ARM: self.layers[X86]}, user=True)):
            with self.subTest(modes=modes), self.assertRaises(ValueError):
                self.publish(**modes)
            self.assertFalse(self.path.exists())

    def test_reject_incomplete_base_manifests(self):
        for target, container, field in ((X86, None, "initrd"), (X86, None, "objects"),
                                         (X86, "objects", "kernel"), (ARM, "sha256", "initrd")):
            path = self.folders[target] / "generation.json"
            original = path.read_bytes()
            info = json.loads(original)
            fields = info[container] if container else info
            del fields[field]
            path.write_text(json.dumps(info))
            with self.subTest(target=target, field=field), self.assertRaises(ValueError):
                self.publish(user=True, home=self.layers)
            self.assertFalse(self.path.exists())
            path.write_bytes(original)

    def test_reject_wrong_base_or_wrong_kernel_even_with_fresh_fingerprint(self):
        for target in guest.TARGETS:
            path = self.layers[target] / "manifest.json"
            original = path.read_bytes()
            for field in ("base", "kernel"):
                path.write_text(json.dumps({**json.loads(original), field: "a" * 64}))
                with self.subTest(target=target, field=field), self.assertRaises(ValueError):
                    self.publish(user=True, home=self.layers)
                self.assertFalse(self.path.exists())
            path.write_bytes(original)
        # Recompute the manifest hash after changing the kernel release.
        kernel = self.layers[ARM] / "Image"
        kernel.write_bytes(kernel.read_bytes().replace(b"7.4.0", b"7.4.1"))
        path = self.layers[ARM] / "manifest.json"
        path.write_text(json.dumps({**json.loads(path.read_bytes()), "kernel": image.sha(kernel)}))
        with self.assertRaises(ValueError):
            self.publish(user=True, home=self.layers)
        self.assertFalse(self.path.exists())

    def test_changed_members_after_publication_with_fresh_zip_checksums(self):
        self.publish(user=True, home=self.layers)
        with zipfile.ZipFile(self.path) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
            comment = archive.comment
        replacements = {
            f"{ARM}/home.Image": members[f"{ARM}/Image"],
            f"{ARM}/home.json": members[f"{X86}/home.json"],
            f"{X86}/home.cpio": members[f"{ARM}/home.cpio"],
            f"{ARM}/home.cpio": members[f"{X86}/home.cpio"],
            f"{X86}/initrd": members[f"{X86}/initrd"] + bytes(512),
            **{name: members[name] + b"\n" for name in guest.HOME_PROGRAMS},
        }
        changed = self.work / "changed.pyz"
        for member, replacement in replacements.items():
            self.assertNotEqual(members[member], replacement)
            with zipfile.ZipFile(changed, "w") as archive:
                archive.comment = comment
                for name, data in members.items():
                    archive.writestr(name, replacement if member == name else data)
            target = ARM if member.startswith(ARM + "/") else X86
            with self.subTest(member=member), ExitStack() as stack, self.assertRaises(ValueError):
                guest.load(changed, stack, target, store=EMPTY)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
