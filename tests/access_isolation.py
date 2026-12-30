#!/usr/bin/env python3
"""Exercise the actual release reader on small, synthetic initramfs layers."""
import os
from pathlib import Path
import stat
import tempfile
import unittest

from workstation_access_image import image, inventory


class AccessIsolation(unittest.TestCase):
    def layer(self, name, content=b"synthetic"):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "tree"
            entry = folder / name
            entry.parent.mkdir(parents=True)
            entry.write_bytes(content)
            entry.chmod(0o755)
            target = Path(work) / "layer.cpio"
            image.cpio(folder, target)
            return target.read_bytes()

    def test_only_simulator(self):
        clean = self.layer("bin/doas-rs")
        self.assertIn(b"bin/doas-rs", inventory(clean))
        # Test published names independent of the reader's own exclusion list.
        for name in (
            "bin/sudo", "bin/su", "bin/login-probe", "bin/verdict-probe", "bin/console-local",
            "bin/doas-rs-test", "bin/check-access", "bin/run-user", "etc/nixith/ask", "etc/nixith/console-input",
            "etc/nixith/interrupt-action", "etc/nixith/revision-action", "etc/nixith/alternate",
            "etc/nixith/update-action", "etc/nixith/.access.next", "fixed/ask", "fixed/access.plan",
            "root/first", "root/second", "root/volume", "fixed/volume", "fixed/crypto-drivers",
            "bin/measure-auth", "bin/measure-action", "bin/access-menu", "etc/nixith/timing-input", "root/paired-token", "root/paired-record", "root/samples",
            "etc/shadow", "etc/sudoers", "etc/sudoers-rs", "etc/pam.d/sudo", "etc/pam.d/nx-doas",
            "lib/auth/pam_nx_test.so", "libexec/nixith/identity", "libexec/nixith/unix_chkpwd",
        ):
            with self.subTest(path=name):
                lab = self.layer(name)
                for data in (clean + lab, lab + clean):
                    with self.assertRaisesRegex(ValueError, "authentication fixture"):
                        inventory(data)

    def test_timing_fixture_cannot_be_renamed(self):
        for marker in (b"NX-TIMING ", b"NX-COST ", b"NX-ACTION-COST ", b"/run/nx-timed-action", b"/run/access-screen", b"nixith.access-console=1",
                       b"NX-SERVICE ready pid=", b"nx-verifier\0"):
            data = self.layer("bin/unexpected", marker)
            with self.assertRaisesRegex(ValueError, "authentication lab content"):
                inventory(data)

    def test_files_with_special_bits_even_if_overlaid(self):
        plain = self.layer("bin/doas-rs")
        # Only the serialized newc mode changes. No local file receives special bits.
        mode = f"{stat.S_IFREG | 0o755:08x}".encode()
        self.assertEqual(plain.count(mode), 1)
        for mask in (stat.S_ISUID, stat.S_ISGID):
            with self.subTest(mask=mask):
                elevated = plain.replace(mode, f"{stat.S_IFREG | 0o755 | mask:08x}".encode())
                with self.assertRaisesRegex(ValueError, "set-ID file"):
                    inventory(elevated + plain)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("use an ordinary build account")
    unittest.main()
