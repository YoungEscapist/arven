#!/usr/bin/env python3
"""Exercise the UEFI inputs, descriptor lifetime and VM boundaries without a boot."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess as sp
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import make_uefi as build  # noqa: E402
import uefi_runtime as vm  # noqa: E402
import profile_archive as fixtures  # noqa: E402
import profile_start  # noqa: E402


class PersonalPayload(unittest.TestCase):
    # Reuse tiny deterministic 7.4.0 images. No firmware or real disk is needed.
    generation = fixtures.ProfileArchive.generation
    user_profiles = fixtures.ProfileArchive.user_profiles
    publish = fixtures.ProfileArchive.publish

    def setUp(self):
        fixtures.ProfileArchive.setUp(self)
        self.stage = self.work / "efi"
        self.stage.mkdir()
        self.publish(**self.modes)

    def start_profile(self):
        consoles = {target: self.profiles[target] / "boot-console" for target in build.lab.TARGETS}
        for target, path in consoles.items():
            path.write_bytes(profile_start.console(target))
        self.path = self.work / "profile-v2.pyz"
        self.publish(**self.modes, consoles=consoles)
        with zipfile.ZipFile(self.path) as archive:
            self.assertTrue(archive.comment.startswith(build.lab.START_PROFILE))
            members = {n: archive.read(n) for n in archive.namelist()}
            for target, path in consoles.items():
                self.assertEqual(members[f"{target}/boot-console"], path.read_bytes())
            return archive.comment, members

    def test_v2_stages_the_same_inactive_guest_as_v1(self):
        previous = self.work / "previous"
        previous.mkdir()
        old = build.stage_profile(self.path, previous)
        _, members = self.start_profile()
        # A UEFI disk has no supplied draft, even if its archive supports activation.
        with patch.object(profile_start, "console", side_effect=AssertionError("unexpected local console")):
            hashes = build.stage_profile(self.path, self.stage)
        self.assertNotEqual(old["profile"], hashes["profile"])
        self.assertEqual(hashes["profile"], build.image.sha(self.path))
        self.assertEqual((self.stage / build.USER_MARKER).read_text(), hashes["profile"] + "\n")
        self.assertEqual(set(p.name for p in self.stage.iterdir()), {"VMLINUX", "INITRD", build.USER_MARKER})
        for filename, field in (("VMLINUX", "bzImage"), ("INITRD", "initrd")):
            self.assertEqual(hashes[field], old[field])
            self.assertEqual((self.stage / filename).read_bytes(), (previous / filename).read_bytes())
        payload = (self.stage / "INITRD").read_bytes()
        self.assertEqual(payload, members[f"{vm.SYSTEM}/initrd"] + members[f"{vm.SYSTEM}/profile.cpio"])
        for target in build.lab.TARGETS:
            self.assertNotIn(members[f"{target}/boot-console"], payload)
            self.assertNotIn(members[f"{target}/home.cpio"], payload)
        self.assertNotIn(b"NIXITH-PROFILE-APPLIED", payload)

    def test_v2_rejects_damaged_startup_scripts_even_without_activation(self):
        key, members = self.start_profile()
        for target in build.lab.TARGETS:
            # Even the ARM script is covered by the dual-architecture fingerprint.
            name = f"{target}/boot-console"
            other, = (t for t in build.lab.TARGETS if t != target)
            for problem, replacement in (("missing", None), ("edited", members[name] + b"\n"),
                                         ("swapped", members[f"{other}/boot-console"])):
                with zipfile.ZipFile(self.path, "w") as archive:
                    archive.comment = key
                    for member, value in members.items():
                        if member != name or replacement is not None:
                            archive.writestr(member, replacement if member == name else value)
                with self.subTest(target=target, problem=problem), self.assertRaises(ValueError):
                    build.stage_profile(self.path, self.stage)
                self.assertEqual(list(self.stage.iterdir()), [])

    def test_only_verified_x86_profile_goes_to_fat(self):
        # Even a correctly fingerprinted archive can contain arbitrary Python.
        # The builder must never execute it, or copy it to the disk.
        with zipfile.ZipFile(self.path) as source:
            data = {n: source.read(n) for n in source.namelist()}
        guest = build.lab
        for name in (*guest.PROGRAMS, *guest.HOME_PROGRAMS):
            data[name] = b'raise Exception("unexpected execution of embedded code")\n'
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.comment = guest.fingerprint(
                data, {t: data[f"{t}/generation.json"] for t in guest.TARGETS}, user=True,
                home={t: data[f"{t}/home.json"] for t in guest.TARGETS},
                profile={t: data[f"{t}/profile.json"] for t in guest.TARGETS})
            for name, value in data.items():
                archive.writestr(name, value)
        hashes = build.stage_profile(self.path, self.stage)
        self.assertEqual(set(p.name for p in self.stage.iterdir()), {"VMLINUX", "INITRD", build.USER_MARKER})
        self.assertEqual((self.stage / "VMLINUX").read_bytes(), data[f"{vm.SYSTEM}/bzImage"])
        expected = data[f"{vm.SYSTEM}/initrd"] + data[f"{vm.SYSTEM}/profile.cpio"]
        self.assertEqual((self.stage / "INITRD").read_bytes(), expected)
        self.assertEqual(hashes["initrd"], hashlib.sha256(expected).hexdigest())
        self.assertEqual(hashes["profile"], build.image.sha(self.path))
        self.assertEqual((self.stage / build.USER_MARKER).read_text(), hashes["profile"] + "\n")
        self.assertNotIn(fixtures.DRAFT, expected)
        self.assertNotIn(fixtures.PRIVATE, expected)
        self.assertNotIn(data[f"{vm.SYSTEM}/home.cpio"], expected)

    def test_wrong_kind_and_missing_or_corrupt_layers_fail_before_copy(self):
        with self.assertRaises(ValueError):
            build.stage_lab(self.path, self.stage)
        with zipfile.ZipFile(self.path) as archive:
            expected = archive.comment
            data = {n: archive.read(n) for n in archive.namelist()}
        for entry in ("bzImage", "initrd", "profile.cpio", "profile.json"):
            for bad in (None, b"wrong"):
                name = f"{vm.SYSTEM}/{entry}"
                with zipfile.ZipFile(self.path, "w") as archive:
                    archive.comment = expected
                    for n, value in data.items():
                        if n != name or bad is not None:
                            archive.writestr(n, value if n != name else bad)
                with self.subTest(entry=entry, bad=bad), self.assertRaises(ValueError):
                    build.stage_profile(self.path, self.stage)
                self.assertEqual(list(self.stage.iterdir()), [])

    def test_limit_and_source_changes(self):
        with patch.object(build, "SIZE", 8 << 20), patch.object(build.lab, "load", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "exceed"):
                build.stage_profile(self.path, self.stage)
        load = build.lab.load

        def change(*args, **kwargs):
            result = load(*args, **kwargs)
            self.path.rename(self.work / "old.pyz")
            self.path.write_bytes((self.work / "old.pyz").read_bytes())
            return result

        with patch.object(build.lab, "load", side_effect=change), self.assertRaisesRegex(ValueError, "changed"):
            build.stage_profile(self.path, self.stage)
        self.assertFalse((self.stage / build.USER_MARKER).exists())


class Firmware(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        for name in vm.SIZES:
            (self.directory / name).write_bytes(b"test")
        self.hashes = {name: "a" * 64 for name in (*vm.PAYLOADS, vm.DISK)}
        self.hashes.update(vm.FIRMWARE)
        self.metadata = self.directory / "manifest.json"
        self.data = dict(format=vm.FORMAT, system=vm.SYSTEM, kernel=vm.VERSION, sha256=self.hashes)
        self.metadata.write_text(json.dumps(self.data))

    def test_exact_inputs(self):
        self.assertEqual(self.hashes, vm.manifest(self.directory))
        for field in ("format", "system", "kernel", "extra"):
            self.metadata.write_text(json.dumps({**self.data, field: "other"}))
            with self.assertRaises(ValueError):
                vm.manifest(self.directory)
        for field in self.hashes:
            hashes = {**self.hashes, field: "b" * 64 if field in vm.FIRMWARE else "bad"}
            self.metadata.write_text(json.dumps({**self.data, "sha256": hashes}))
            with self.assertRaises(ValueError):
                vm.manifest(self.directory)

    def test_user_manifest_cannot_relabel_the_lab(self):
        with self.assertRaises(ValueError):
            vm.manifest(self.directory, user=True)
        hashes = dict(self.hashes)
        hashes["profile"] = hashes.pop("lab")
        self.assertNotEqual(vm.identifiers(hashes), vm.identifiers(self.hashes))
        self.metadata.write_text(json.dumps({**self.data, "format": vm.USER_FORMAT, "sha256": hashes}))
        self.assertEqual(hashes, vm.manifest(self.directory, user=True))
        with self.assertRaises(ValueError):
            vm.manifest(self.directory)
        for tag, fields in ((vm.FORMAT, hashes), (vm.USER_FORMAT, self.hashes),
                            (vm.USER_FORMAT, {**hashes, "lab": hashes["profile"]})):
            self.metadata.write_text(json.dumps({**self.data, "format": tag, "sha256": fields}))
            for user in (True, False):
                with self.assertRaises(ValueError):
                    vm.manifest(self.directory, user=user)

    def test_user_boot_uses_distinct_vm_serial(self):
        fds = dict(zip(vm.SIZES, (20, 21, 22), strict=True))
        self.assertNotEqual(vm.SERIAL, vm.USER_SERIAL)
        for user, required, denied in ((True, vm.USER_SERIAL, vm.SERIAL), (False, vm.SERIAL, vm.USER_SERIAL)):
            args = vm.command(fds, tcg=True, user=user)
            self.assertEqual(args[args.index("-smbios") + 1], "type=1,serial=" + required)
            self.assertNotIn(denied, " ".join(args))
            self.assertEqual(args[args.index("-nic") + 1], "none")
            self.assertFalse({"-kernel", "-initrd", "-append", "-fsdev", "-virtfs"}.intersection(args))

    def test_user_uefi_cli_uses_only_the_read_only_image(self):
        path = self.directory / "UEFI user"
        env = dict(os.environ, NIXITH_USER_UEFI=str(path), NIXITH_UEFI="/wrong", QEMU="/missing/qemu")
        command = [sys.executable, root / "preview"]
        selected = sp.check_output([*command, "user", "--uefi", "--source"], cwd=self.directory,
                                   env=env, text=True, timeout=10)
        self.assertEqual(Path(selected.strip()), path)
        for flags in ([], ["uefi"], ["apps"], ["system"], ["user", "--packages"],
                      ["user", "--live"], ["user", "--rebuild"], ["user", "--system", "aarch64-linux"],
                      ["user", "--network"], ["user", "--nixpkgs"], ["user", "--archive", "ignored.pyz"],
                      ["user", "--home", "ignored"], ["user", "--config", "ignored.nith"],
                      ["user", "--memory", "640"], ["user", "--export", "ignored"]):
            result = sp.run([*command, *flags, "--uefi"], cwd=self.directory, env=env,
                            stdin=sp.DEVNULL, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2, (flags, result.stderr))
            self.assertNotIn(b"Traceback", result.stderr)
        self.assertFalse(path.exists() or (self.directory / "ignored").exists())

    def test_directory_contents_and_ownership_modes(self):
        extra = self.directory / "extra"
        extra.touch()
        with self.assertRaises(ValueError):
            vm.manifest(self.directory)
        extra.unlink()
        self.metadata.chmod(0o620)
        with self.assertRaises(ValueError):
            vm.manifest(self.directory)
        self.metadata.chmod(0o600)
        self.directory.chmod(0o770)
        with self.assertRaises(ValueError):
            vm.manifest(self.directory)

    def test_no_follow_and_no_device_reads(self):
        for path in (self.directory / "link", self.directory / "pipe"):
            if path.name == "link":
                path.symlink_to(self.metadata)
            else:
                os.mkfifo(path)
            with patch.object(os, "open", side_effect=AssertionError), self.assertRaises(ValueError):
                vm.regular(path)
        with self.assertRaises(ValueError):
            vm.regular(self.metadata, 0)
        self.metadata.write_bytes(b" " * 8193)
        with self.assertRaises(ValueError):
            vm.regular(self.metadata)

    def test_rejects_bad_hash_before_launch(self):
        with patch.dict(vm.SIZES, {vm.DISK: 4}), ExitStack() as stack:
            with self.assertRaisesRegex(ValueError, "digest"):
                vm.copy_input(self.directory / vm.DISK, "0" * 64, stack)
        with patch.object(os, "execvp", side_effect=AssertionError), self.assertRaises(ValueError):
            vm.launch(self.directory, check=False, tcg=False)

    def test_sealed_disk_and_code_ephemeral_variables(self):
        digest = hashlib.sha256(b"test").hexdigest()
        with patch.dict(vm.SIZES, dict.fromkeys(vm.SIZES, 4)), ExitStack() as stack:
            def stage(name):
                return vm.copy_input(self.directory / name, digest, stack)

            for name in (vm.DISK, vm.CODE):
                fd = stage(name)
                with self.assertRaises(PermissionError):
                    os.pwrite(fd, b"x", 1)
            writable = stage(vm.VARS)
            os.pwrite(writable, b"boot", 0)
            for size in (3, 5):
                with self.assertRaises(PermissionError):
                    os.ftruncate(writable, size)
            self.assertEqual(os.pread(writable, 4, 0), b"boot")
            self.assertEqual(os.pread(stage(vm.VARS), 4, 0), b"test")
            self.assertEqual((self.directory / vm.VARS).read_bytes(), b"test")
        with self.assertRaises(OSError):
            os.fstat(writable)

    def test_gpt_binds_payload_hashes_and_partition(self):
        disk, part = vm.identifiers(self.hashes)
        with (self.directory / vm.DISK).open("w+b") as output:
            output.truncate(34 * 512)
            fd = output.fileno()
            os.pwrite(fd, b"EFI PART", 512)
            os.pwrite(fd, disk.bytes_le + struct.pack("<QII", 2, 128, 128), 512 + 56)
            os.pwrite(fd, vm.ESP.bytes_le + part.bytes_le + struct.pack("<QQ", 2048, 260095), 1024)
            vm.check_layout(fd, self.hashes)
            renamed = dict(self.hashes)
            renamed["profile"] = renamed.pop("lab")
            with self.assertRaises(ValueError):
                vm.check_layout(fd, renamed)
            for name in vm.PAYLOADS:
                with self.assertRaises(ValueError):
                    vm.check_layout(fd, {**self.hashes, name: "f" * 64})
            for pos in (512, 512 + 72, 1024, 1024 + 32, 1024 + 128):
                saved = os.pread(fd, 1, pos)
                os.pwrite(fd, b"!", pos)
                with self.assertRaises(ValueError):
                    vm.check_layout(fd, self.hashes)
                os.pwrite(fd, saved, pos)

    def test_ordinary_file_destination_only(self):
        with patch.object(build, "tool", side_effect=AssertionError):
            for target in (self.directory, self.metadata, self.directory / "dangling"):
                if not target.exists():
                    target.symlink_to("missing")
                with self.assertRaisesRegex(ValueError, "new regular output"):
                    build.build(type("Options", (), {"output": target}))

    def test_firmware_bytes_are_pinned_even_for_direct_input(self):
        with patch.dict(vm.SIZES, {vm.CODE: 4, vm.VARS: 4}), \
                tempfile.TemporaryDirectory() as output, self.assertRaisesRegex(ValueError, "firmware bytes"):
            build.stage_firmware(self.directory, None, Path(output), nit=None, cache=None, fetch=False)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
