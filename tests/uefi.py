#!/usr/bin/env python3
"""Exercise the UEFI inputs, descriptor lifetime and VM boundaries without a boot."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import make_uefi as build  # noqa: E402
import uefi_runtime as vm  # noqa: E402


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
