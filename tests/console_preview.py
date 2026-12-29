#!/usr/bin/env python3
"""The interactive launcher may only hand anonymous, bounded drives to QEMU."""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_runtime as preview
import uefi_runtime as vm


class Preview(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.stack = stack
        self.work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.disk = preview.new_disk(stack)

    def fake(self, name, size, seals):
        fd = os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        self.stack.callback(os.close, fd)
        os.ftruncate(fd, size)
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, seals)
        return fd

    def firmware(self):
        return {name: self.fake(name, vm.SIZES[name], preview.BOUNDS | (fcntl.F_SEAL_WRITE if name == vm.CODE else 0))
                for name in vm.FIRMWARE}

    def test_isolated_and_removable(self):
        fw = self.firmware()
        medium = self.fake(vm.DISK, vm.SIZES[vm.DISK], preview.BOUNDS | fcntl.F_SEAL_WRITE)
        install, fds = preview.command(fw, medium, self.disk, tcg=True)
        for option, value in (("-nic", "none"), ("-monitor", "none"), ("-display", "gtk,gl=off"), ("-accel", "tcg")):
            self.assertEqual(install[install.index(option)+1], value)
        self.assertIn("-nodefaults", install)
        self.assertIn("-no-user-config", install)
        self.assertIn("-no-reboot", install)
        self.assertEqual(set(fds), {*fw.values(), self.disk, medium})
        drives = [install[i+1] for i, arg in enumerate(install) if arg == "-drive"]
        self.assertEqual(len(drives), 4)
        self.assertTrue(all("/proc/self/fd/" in drive for drive in drives))
        self.assertTrue(any("id=stick" in drive and "readonly=on" in drive for drive in drives))
        installed, after = preview.command(fw, None, self.disk)
        self.assertNotIn("-no-reboot", installed)
        self.assertNotIn(medium, after)
        self.assertNotIn("id=stick", " ".join(installed))
        self.assertNotIn("usb-storage", " ".join(installed))
        self.assertEqual(set(after), {*fw.values(), self.disk})

    def test_rejects_regular_aliased_unbounded_and_writable_inputs(self):
        fw = self.firmware()
        with (self.work / "disk").open("xb") as stream:
            stream.truncate(preview.TARGET)
            for fd in (stream.fileno(), fw[vm.VARS],
                       self.fake("nx-console-preview", preview.TARGET, 0),
                       self.fake("nx-console-preview", preview.TARGET - 512, preview.BOUNDS)):
                with self.assertRaises(ValueError):
                    preview.command(fw, None, fd)
        with self.assertRaises(ValueError):
            preview.command(fw, self.fake(vm.DISK, vm.SIZES[vm.DISK], preview.BOUNDS), self.disk)
        with self.assertRaises(ValueError):
            preview.command(fw, None, None)

    def test_incomplete_installation_cannot_boot(self):
        self.assertFalse(preview.ready(self.disk, {}))
        for at, data in ((512, b"EFI PART"), (preview.TARGET-512, b"EFI PART"),
                         ((1 << 20)+82, b"FAT32   "), ((1 << 20)+510, b"\x55\xaa"),
                         ((129 << 20)+1080, b"\x53\xef")):
            os.pwrite(self.disk, data, at)
        with self.assertRaisesRegex(ValueError, "invalid GPT"):
            preview.ready(self.disk, {})

    def test_corrupt_manifest_or_symlink(self):
        digest = "f"*64
        data = {"format":"nixith-console-1", "role":"install", "system":vm.SYSTEM, "version":vm.VERSION,
                "bytes":1, "sha256":{name:digest for name in ("kernel", "initrd", preview.APP, vm.DISK)}}
        path = self.work / "manifest.json"
        for details in (None, {}, {"esp": {"offset": -1, "sha256": digest}, "profile":digest, "system_template":{}}):
            path.write_text(json.dumps({**data, "details":details}))
            with self.assertRaisesRegex(ValueError, "metadata"):
                preview.load(self.work, self.stack, "install")
        path.unlink()
        path.symlink_to("missing")
        with self.assertRaises(ValueError):
            preview.load(self.work, self.stack, "install")

    def test_preview_cannot_add_host_disks_or_network(self):
        for arg in ("--network", "--packages", "--home=host", "--export=data", "--config=test",
                    "--live", "--uefi", "--disk=/dev/fake", "--system=aarch64-linux"):
            result = sp.run([sys.executable, ROOT/"preview", "installer", arg], cwd=self.work,
                            env=dict(os.environ, QEMU="/nonexistent"), capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2, arg)
        self.assertEqual(list(self.work.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
