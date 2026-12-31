#!/usr/bin/env python3
"""Exercise Access Lab archive, memory loading and offline QEMU guards."""
from contextlib import ExitStack
import hashlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import access_console as app  # noqa: E402


class AccessInputs(unittest.TestCase):
    def archive(self, fault=None):
        blob, rows = io.BytesIO(), {}
        contents = {}
        for name in app.LIMITS:
            if name == "bzImage":
                contents[name] = b"\x00kernel"
            elif name.endswith(".cpio"):
                contents[name] = b"070701fake-cpio-" + name.encode()
            else:
                contents[name] = b"#!/usr/bin/env python3\n" + name.encode()
        if fault == "empty":
            contents["portable.py"] = b""
        if fault == "format":
            contents["doas-rs.cpio"] = b"not-newc"
        if fault == "provider":
            contents["sudo-rs.cpio"] = contents["doas-rs.cpio"]
        if fault == "selector":
            contents[app.choice.IMAGE] = contents["sudo-rs.cpio"]
        if fault == "reviewer":
            contents[app.review.IMAGE] = contents[app.choice.IMAGE]
        for name, data in contents.items():
            rows[name] = hashlib.sha256(data).hexdigest()
        if fault == "bad-digest":
            rows["bzImage"] = "x" * 64
        if fault == "payload-hash":
            rows["doas-rs.cpio"] = "0" * 64
        if fault == "script-hash":
            rows["portable.py"] = "0" * 64
        with zipfile.ZipFile(blob, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, data in contents.items():
                zf.writestr("bzImage.typo" if fault == "typo" and name == "bzImage" else name, data)
            if fault == "extra":
                zf.writestr("user-data", b"should not be accepted")
            index = app.manifest(rows)
            if fault == "old-version":
                index = index.replace(b"nixith-access-lab-8", b"nixith-access-lab-7")
            if fault == "verifier":
                index = index.replace(b"nx-verifier", b"nx-identity")
            zf.writestr(app.INDEX, index + (b" " if fault == "noncanonical" else b""))
        return blob, contents

    def test_inventory_hashes_and_rejections(self):
        blob, contents = self.archive()
        with zipfile.ZipFile(blob) as zf:
            rows = app.validate(zf)
        self.assertEqual(set(rows), set(app.LIMITS))
        self.assertEqual(rows["bzImage"], hashlib.sha256(contents["bzImage"]).hexdigest())
        self.assertNotEqual(rows["doas-rs.cpio"], rows["sudo-rs.cpio"])
        for fault in ("typo", "extra", "empty", "provider", "selector", "reviewer", "script-hash", "bad-digest", "noncanonical",
                      "old-version", "verifier"):
            blob, _ = self.archive(fault)
            with zipfile.ZipFile(blob) as zf, self.subTest(fault=fault):
                with self.assertRaises(ValueError):
                    app.validate(zf)

    def test_wrong_payload_and_invalid_archive_stay_unlaunchable(self):
        for fault, expected in (("format", "uncompressed"), ("payload-hash", "checksum mismatch")):
            blob, _ = self.archive(fault)
            with zipfile.ZipFile(blob) as zf, ExitStack() as stack, self.subTest(fault=fault):
                rows = app.validate(zf)
                with patch.object(app.vm, "kernel_version", return_value="7.4.0"):
                    with self.assertRaisesRegex(ValueError, expected):
                        app.load(zf, rows, stack, "doas-rs")

    def test_single_74_kernel_and_provider_memory_images(self):
        blob, _ = self.archive()
        with zipfile.ZipFile(blob) as zf:
            rows = app.validate(zf)
            with patch.object(app.vm, "kernel_version", return_value="7.4.0") as version:
                for provider in app.PROVIDERS:
                    with ExitStack() as stack:
                        fds, kernel, initrd = app.load(zf, rows, stack, provider)
                        self.assertEqual(len(fds), 2)
                        for fd in fds:
                            self.assertFalse(os.get_inheritable(fd))
                            with self.assertRaises(PermissionError):
                                os.pwrite(fd, b"x", 0)
                        self.assertEqual(app.vm.sha(kernel), rows["bzImage"])
                        self.assertEqual(app.vm.sha(initrd), rows[provider + ".cpio"])
                        self.assertEqual(initrd.read_bytes()[:6], b"070701")
                self.assertEqual(version.call_count, 2)
            for provider in ("sudo", "doas-rs ", "../doas-rs"):
                with self.assertRaises(ValueError):
                    app.load(zf, rows, ExitStack(), provider)
            with patch.object(app.vm, "kernel_version", return_value="7.4.1"):
                with ExitStack() as stack, self.assertRaisesRegex(ValueError, "7.4.0"):
                    app.load(zf, rows, stack, app.PROVIDERS[0])

    def test_offline_serial_qemu_has_no_storage_devices_or_monitors(self):
        base = ["qemu-system-x86_64", "-accel", "tcg", "-append", "console=ttyS0"]
        safe = base + ["-nic", "none", "-display", "none", "-serial", "chardev:tty",
                       "-chardev", "stdio,id=tty,signal=off"]
        with patch.object(app.vm, "qemu", return_value=safe.copy()):
            cmd = app.command("kernel", "initrd", True)
        self.assertIn("nixith.access-test=1", cmd[cmd.index("-append") + 1].split())
        self.assertEqual(cmd.count("-nic"), 1)
        self.assertFalse(set(cmd) & {"-drive", "-virtfs", "-fsdev", "-device", "-blockdev",
                                     "-netdev", "-hda", "-qmp", "-monitor"})
        self.assertIn("nixith.access-console=1", cmd[cmd.index("-append") + 1].split())
        for option, value in (("-nic", "user"), ("-display", "gtk"), ("-serial", "stdio"),
                              ("-chardev", "socket,id=tty")):
            bad = safe.copy()
            bad[bad.index(option) + 1] = value
            with patch.object(app.vm, "qemu", return_value=bad):
                with self.subTest(option=option), self.assertRaisesRegex(ValueError, "offline serial"):
                    app.command("kernel", "initrd", False)
        for option in ("-nic", "-device", "-drive", "-monitor", "-qmp", "-fsdev", "-virtfs", "-netdev",
                       "-hda", "-blockdev"):
            with patch.object(app.vm, "qemu", return_value=safe + [option, "test"]):
                with self.subTest(option=option), self.assertRaises(ValueError):
                    app.command("kernel", "initrd", False)


if __name__ == "__main__":
    unittest.main()
