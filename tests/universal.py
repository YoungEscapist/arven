#!/usr/bin/env python3
"""Check bounded universal archives, private inputs and sealed payloads without QEMU."""
from contextlib import ExitStack
import fcntl
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import arm64_runtime as arm  # noqa: E402
import image  # noqa: E402
import make_universal as builder  # noqa: E402
import universal_guest as guest  # noqa: E402
import vm_diff  # noqa: E402
import vm_pack  # noqa: E402


X86 = "x86_64-linux"


class Universal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.state = self.work / "history"
        self.path = self.work / "universal.pyz"
        self.folders = {target: self.work / target for target in guest.TARGETS}
        for target in guest.TARGETS:
            self.generation(target)

    def generation(self, target, *, packages=("hello",), hostname="one", revision="a", index="0",
                   source=False, console_uid=None):
        directory = self.folders[target]
        directory.mkdir(exist_ok=True)
        kernel = bytearray(1024)
        if target == arm.TARGET:
            kernel[56:60] = b"ARM\x64"
            struct.pack_into("<QQ", kernel, 16, len(kernel), 0)
            banner = b"Linux version 7.4.0 "
            kernel[80:80 + len(banner)] = banner
        else:
            kernel[0x202:0x206] = b"HdrS"
            kernel[0x20e:0x210] = (0x50).to_bytes(2, "little")
            kernel[0x250:0x256] = b"7.4.0 "
        name = guest.TARGETS[target]
        (directory / name).write_bytes(kernel)
        (directory / "nit.lock").write_text(
            f"nit-lock-v1\tnit-index-v1\t{revision * 40}\t{target}\tsha256:{index * 52}\t{len(packages)}\n"
            + "".join(f"{package}\t1\t/nix/store/{'a' * 32}-{package}-1\n" for package in packages))
        with tempfile.TemporaryDirectory(dir=self.work) as tmp:
            tree = Path(tmp) / "layer"
            tree.mkdir()
            if source:
                (tree / "etc/nixith/source").mkdir(parents=True)
            data = Path(tmp) / "part"
            image.cpio(tree, data)
            objects = dict.fromkeys(image.parts, image.sha(data))
            (directory / "initrd").write_bytes(data.read_bytes() * len(image.parts))
        sha = {n: image.sha(directory / n) for n in (name, "nit.lock", "initrd")}
        objects["kernel"] = sha[name]
        meta = dict(kernel="7.4.0", objects=objects, system={**arm.SYSTEM, "hostname": hostname})
        if console_uid is not None:
            meta["console_uid"] = console_uid
        if target == arm.TARGET:
            meta.update(format=arm.SAVED, target=target, sha256=sha)
        else:
            meta.update(format="nixith-generation-1", initrd=sha["initrd"], lock=sha["nit.lock"])
        (directory / "generation.json").write_text(json.dumps(meta))
        return meta

    def publish(self, **modes):
        vm_pack.archive(self.state, self.path, lambda candidate: builder.encode(self.folders, candidate, **modes))

    def user_profiles(self, *, hostname="nixith-user", packages=("hello", "ripgrep")):
        for target in guest.TARGETS:
            self.generation(target, hostname=hostname, packages=packages, console_uid=1000)

    def test_user_archive_is_distinct_from_root_and_lab(self):
        self.user_profiles()
        for modes in ({}, dict(lab=True), dict(lab=True, user=True)):
            with self.subTest(modes=modes), self.assertRaises(ValueError):
                self.publish(**modes)
            self.assertFalse(self.path.exists())
        self.publish(user=True)
        with zipfile.ZipFile(self.path) as archive:
            self.assertTrue(archive.comment.startswith(guest.USER))
            manifests = guest.inspect(archive)
        for target in guest.TARGETS:
            with ExitStack() as stack:
                meta, _, _ = guest.load(self.path, stack, target)
                self.assertEqual(meta, manifests[target])
                self.assertEqual(meta["console_uid"], 1000)
                self.assertEqual(meta["system"], {**arm.SYSTEM, "hostname": "nixith-user"})

    def test_user_requires_both_uids_and_exact_public_selection(self):
        for target in guest.TARGETS:
            for uid in (None, 0, "1000"):
                self.user_profiles()
                self.generation(target, hostname="nixith-user", packages=("hello", "ripgrep"), console_uid=uid)
                with self.subTest(target=target, uid=uid), self.assertRaises(ValueError):
                    self.publish(user=True)
                self.assertFalse(self.path.exists())
        # Agreement across architectures alone does not establish a user profile.
        for changes in (dict(hostname="personal"), dict(packages=("hello",)),
                        dict(packages=("hello", "jq", "ripgrep"))):
            self.user_profiles(**changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.publish(user=True)
            self.assertFalse(self.path.exists())

    def test_ordinary_archive_cannot_be_relabelled_as_user(self):
        for target in guest.TARGETS:
            self.generation(target, hostname="nixith-user", packages=("hello", "ripgrep"))
        self.publish()
        with zipfile.ZipFile(self.path, "a") as archive:
            sources = {name: archive.read(name) for name in guest.PROGRAMS}
            manifests = {target: archive.read(f"{target}/generation.json") for target in guest.TARGETS}
            archive.comment = guest.fingerprint(sources, manifests, user=True)
        with zipfile.ZipFile(self.path) as archive, self.assertRaises(ValueError):
            guest.inspect(archive)

    def test_arm_user_requires_saved_generation_without_personal_mode(self):
        self.user_profiles()
        directory = self.folders[arm.TARGET]
        self.assertEqual(arm.validate(directory, saved=True, user=True)["format"], arm.SAVED)
        for modes in (dict(saved=True), dict(saved=True, personal=True, user=True), dict(user=True)):
            with self.subTest(modes=modes), self.assertRaises(ValueError):
                arm.validate(directory, **modes)
        manifest = directory / "generation.json"
        info = json.loads(manifest.read_bytes())
        info["format"] = arm.FORMAT
        info.pop("objects")
        manifest.write_text(json.dumps(info))
        with self.assertRaises(ValueError):
            self.publish(user=True)
        self.assertFalse(self.path.exists())

    def test_editable_lab_has_a_distinct_identity_and_requires_the_public_profile(self):
        for target in guest.TARGETS:
            self.generation(target, hostname="nixith", packages=("ripgrep",))
        manifest = self.folders[arm.TARGET] / "generation.json"
        info = json.loads(manifest.read_bytes())
        with self.assertRaises(ValueError):
            builder.encode(self.folders, self.work / "private.pyz", lab=True)
        info["format"] = arm.FORMAT
        info.pop("objects")
        manifest.write_text(json.dumps(info))
        with self.assertRaises(ValueError):
            builder.encode(self.folders, self.work / "mislabelled.pyz")
        builder.encode(self.folders, self.path, lab=True)
        with zipfile.ZipFile(self.path) as archive:
            self.assertTrue(archive.comment.startswith(guest.LAB))
            guest.inspect(archive)
        info["system"]["hostname"] = "personal"
        manifest.write_text(json.dumps(info))
        self.generation(X86, hostname="personal", packages=("ripgrep",))
        with self.assertRaisesRegex(ValueError, "public Nith lab"):
            builder.encode(self.folders, self.work / "another.pyz", lab=True)

    def test_only_selected_images_are_materialized_and_sealed(self):
        self.publish()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o700)
        self.assertFalse(self.state.exists())
        for target in guest.TARGETS:
            with ExitStack() as stack:
                meta, descriptors, files = guest.load(self.path, stack, target)
                self.assertEqual(meta["system"]["hostname"], "one")
                for fd, path in zip(descriptors, files, strict=True):
                    self.assertFalse(os.get_inheritable(fd))
                    seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
                    self.assertEqual(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & seals, seals)
                    self.assertTrue(path.exists())
            self.assertFalse(any(path.exists() for path in files))

    def test_cross_platform_disagreement_is_rejected(self):
        for changes in (dict(packages=("other",)), dict(revision="b"), dict(index="1"), dict(hostname="different")):
            self.generation(arm.TARGET, **changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "disagree"):
                self.publish()
            self.assertFalse(self.path.exists())

    def test_reject_modified_archives_before_publication(self):
        original = builder.write
        wrong = self.work / "wrong"
        wrong.write_bytes(b"changed")
        for member in guest.LIMITS:
            def substitute(archive, name, path):
                original(archive, name, wrong if member == name else path)
            with self.subTest(name=member), patch.object(builder, "write", side_effect=substitute), \
                    self.assertRaises(ValueError):
                self.publish()
            self.assertFalse(self.path.exists())

    def test_invalid_layout_and_changed_identity(self):
        self.publish()
        with ExitStack() as stack:
            with self.assertRaisesRegex(ValueError, "manifest changed"):
                guest.load(self.path, stack, X86, expected=b"wrong")
            with zipfile.ZipFile(self.path, "a") as archive:
                archive.writestr("guest/comments.nith", b"unrelated")
            with self.assertRaisesRegex(ValueError, "unexpected"):
                guest.load(self.path, stack, X86)

    def test_source_directory_refused_in_compiled_layer(self):
        info = self.generation(X86, source=True)
        with self.assertRaisesRegex(ValueError, "source project"):
            vm_diff.contents(self.folders[X86], info, private=True)

    def test_optional_selection_uses_the_same_trusted_index(self):
        source = image.source / "configs/console/system.nith"
        entry = builder.personal.snapshot(source, self.work / "input")
        entry.write_text(entry.read_text().replace("[ripgrep]", "[ripgrep] optional [jq]"))
        with patch.object(builder.local_index, "pins", side_effect=AssertionError("unexpected new catalogue")):
            projects = builder.personal.both_platforms(entry, self.work, image, builder.local_index)
        self.assertEqual(list(projects), list(guest.TARGETS))
        keys = set()
        for platform, path in projects.items():
            lock = path.with_name("catalog.lock")
            keys.add(builder.local_index.lock_id(lock))
            self.assertEqual(image.project_requests(path), (platform, ["jq", "ripgrep"]))
            self.assertEqual(lock.read_text().splitlines()[0].split("\t")[3], platform)
        self.assertEqual(keys, {builder.local_index.lock_id(entry.with_name("catalog.lock"))})

    def test_large_optional_images_warn_but_do_not_reserve_memory(self):
        with patch.object(sys, "stderr", new=io.StringIO()) as errors:
            builder.warn_space(X86, b"nit_optional_kib=131072\n", 160 << 20)
            builder.warn_space(arm.TARGET, b"nit_optional_kib=524288\n", 110 << 20)
            self.assertNotIn(X86, errors.getvalue())
            self.assertIn(arm.TARGET, errors.getvalue())
            self.assertIn("--memory", errors.getvalue())

    def test_non_destructive_cli_errors(self):
        entry = self.work / "none.nith"
        self.path.write_bytes(b"mine")
        with self.assertRaisesRegex(ValueError, "new archive"):
            builder.build(entry, self.path, self.state)
        self.assertEqual(self.path.read_bytes(), b"mine")
        with self.assertRaisesRegex(ValueError, "outside"):
            builder.build(entry, self.state, self.state)
        self.assertFalse(self.state.exists())
        self.state.mkdir()
        with self.assertRaisesRegex(ValueError, "outside"):
            builder.build(entry, self.state / "output.pyz", self.state)
        self.assertFalse(list(self.state.iterdir()))

    def test_competing_writer(self):
        original = image.publish

        def create_first(source, dest):
            self.path.write_bytes(b"mine")
            original(source, dest)

        with patch.object(image, "publish", side_effect=create_first), self.assertRaises(FileExistsError):
            self.publish()
        self.assertEqual(self.path.read_bytes(), b"mine")

    def test_duplicate_names_and_wrong_architecture(self):
        lock = (self.folders[X86] / "nit.lock").read_bytes()
        with self.assertRaises(ValueError):
            guest.selection(lock, arm.TARGET)
        duplicate = lock.replace(b"\t1\n", b"\t2\n", 1) + lock.splitlines(keepends=True)[1]
        with self.assertRaises(ValueError):
            guest.selection(duplicate, X86)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("use a regular user")
    unittest.main()
