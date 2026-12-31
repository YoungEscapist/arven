#!/usr/bin/env python3
"""Check that the UEFI installation exercise can expose only disposable, bounded test devices."""
from contextlib import ExitStack
import fcntl
import hashlib
import os
from pathlib import Path
import tempfile
import unittest

import vm_uefi_install as test
from uefi_install import build, installer, vm


SERIAL = "NX-fedcba9876543210"
DIGEST = "1" * 64


class Installation(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack = stack
        self.medium = self.memory("usb", test.SIZE)
        self.files = {name: self.memory(name, vm.SIZES[name], seal=name == vm.CODE) for name in (vm.CODE, vm.VARS)}
        self.disk = test.blank(stack)

    def memory(self, name, size, *, seal=True):
        fd = os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        self.stack.callback(os.close, fd)
        os.ftruncate(fd, size)
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, test.BOUNDS | (test.FINAL if seal else 0))
        return fd

    def command(self, **overrides):
        args = dict(files=self.files, medium=self.medium, disk=self.disk, serial=SERIAL, tcg=True,
                    refusal=None, extra=None)
        return test.command(**{**args, **overrides})

    def test_only_the_new_disk_and_firmware_vars_are_writable(self):
        args, fds = self.command()
        self.assertEqual(fds, (self.files[vm.CODE], self.files[vm.VARS], self.medium, self.disk))
        self.assertEqual(args[args.index("-accel") + 1], "tcg")
        self.assertEqual(args[args.index("-boot") + 1], "strict=on")
        self.assertEqual(args[args.index("-nic") + 1], "none")
        self.assertFalse({"-bios", "-kernel", "-initrd", "-append", "-blockdev", "-netdev"} & set(args))
        drives = [args[i + 1] for i, flag in enumerate(args) if flag == "-drive"]
        self.assertEqual(len(drives), 4)
        for fd, drive in zip(fds, drives, strict=True):
            self.assertTrue(drive.endswith(f"file=/proc/self/fd/{fd}"))
            self.assertEqual("readonly=on" in drive, fd in (self.files[vm.CODE], self.medium))
        self.assertEqual([x for x in args if "bootindex=" in x],
                         ["usb-storage,bus=usb.0,drive=install,removable=on,bootindex=1"])
        self.assertIn(f"virtio-blk-pci,drive=target,serial={SERIAL}", args)

    def test_reject_links_to_host_files_and_unsealed_or_conflicting_inputs(self):
        regular = self.enterContext((self.work / "disk.raw").open("xb"))
        regular.truncate(test.SIZE)
        for changes in (dict(medium=regular.fileno()), dict(disk=regular.fileno()),
                        dict(disk=self.medium), dict(medium=self.memory("unsealed", test.SIZE, seal=False)),
                        dict(disk=self.memory("not-a-new-target", test.SIZE, seal=False)),
                        dict(serial=SERIAL + ",foo"), dict(extra=self.disk), dict(refusal="extra")):
            with self.subTest(changes=changes), self.assertRaises(AssertionError):
                self.command(**changes)
        self.assertEqual(regular.tell(), 0)

    def test_blank_target_cannot_resize_or_change_after_sealing(self):
        self.assertEqual(os.fstat(self.disk).st_size, test.SIZE)
        for size in (test.SIZE - 512, test.SIZE + 512):
            with self.assertRaises(OSError):
                os.ftruncate(self.disk, size)
        self.assertEqual(os.pwrite(self.disk, b"test", 0), 4)
        fcntl.fcntl(self.disk, fcntl.F_ADD_SEALS, test.FINAL)
        with self.assertRaises(OSError):
            os.pwrite(self.disk, b"other", 0)
        self.assertEqual(os.pread(self.disk, 4, 0), b"test")

    def test_separate_markers_and_layouts(self):
        script = build.configuration(install=SERIAL)
        self.assertEqual(script.count(SERIAL), 2)
        self.assertIn(f"nixith.install={SERIAL} nixith.efi=1", script)
        self.assertIn(build.INSTALL_MARKER, script)
        for key in ("nixith.test=1", build.LAB_MARKER, build.USER_MARKER):
            self.assertNotIn(key, script)
        for user in (True, False):
            regular = build.configuration(user=user)
            self.assertIn("nixith.test=1 nixith.efi=1", regular)
            self.assertNotIn("nixith.install", regular)
        hashes = dict.fromkeys(vm.PAYLOADS[1:], DIGEST)
        ids = {vm.identifiers({**hashes, role: DIGEST}) for role in ("lab", "profile", "installer")}
        self.assertEqual(len(ids), 3)
        with self.assertRaises(ValueError):
            vm.identifiers({**hashes, "installer": DIGEST, "profile": DIGEST})
        with self.assertRaises(ValueError):
            build.configuration(user=True, install=SERIAL)
        with self.assertRaises(ValueError):
            build.configuration(install=SERIAL + "\nboot")

    def test_distinct_size_and_firmware_guards_precede_all_writes(self):
        for uefi, size in ((True, test.SIZE), (False, installer.disk.DISK_SIZE)):
            script = installer._install_script(SERIAL, DIGEST, size=size, uefi=uefi)
            self.assertEqual("/sys/firmware/efi/fw_platform_size" in script, uefi)
            self.assertIn(f'blockdev --getsize64 /dev/vda)" = "{size}"', script)
            self.assertIn(f'test "$(bb stat -c %s /image)" = "{size}"', script)
            self.assertNotIn("@", script.replace('"$@"', '""'))
            digest = hashlib.sha256()
            block = bytes(1 << 20)
            for _ in range(size // len(block)):
                digest.update(block)
            commands = ["stage=firmware", "stage=target", "stage=serial", "stage=size", "stage=not-empty",
                        "check /dev/vda " + digest.hexdigest(), "check /image " + DIGEST,
                        "NIXITH-INSTALL-WRITE", "bb dd if=/image of=/dev/vda", "check /dev/vda " + DIGEST]
            positions = [script.index(command) for command in commands]
            self.assertEqual(positions, sorted(positions))
        for size, serial, digest in ((installer.disk.DISK_SIZE, SERIAL, DIGEST), (0, SERIAL, DIGEST),
                                     (test.SIZE, "*", DIGEST), (test.SIZE, SERIAL, "bad")):
            with self.assertRaises(ValueError):
                installer._install_script(serial, digest, size=size, uefi=True)

    def test_builder_never_consumes_the_published_disk(self):
        source = self.work / "disk.raw"
        source.write_bytes(b"existing image")
        other = self.work / "payload.raw"
        other.symlink_to(source)
        for raw in (source, other):
            with self.assertRaises(ValueError):
                installer._ramfs(self.work, raw, SERIAL, DIGEST, size=test.SIZE, uefi=True)
        self.assertEqual(source.read_bytes(), b"existing image")
        self.assertFalse((self.work / "root").exists())


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("use a regular user")
    unittest.main()
