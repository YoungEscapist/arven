#!/usr/bin/env python3
"""Exercise the guest-only tmpfs budget with a simulated mount and memory size."""
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import image  # noqa: E402


class Space(unittest.TestCase):
    def simulate(self, needed, fs="tmpfs", current=100000, free=20000):
        # Never execute the boot entry point or any real mount command.
        code = (root / "boot/nit-space").read_text().split('if [ "$$" = 1 ]')[0]
        code = code.replace("</proc/meminfo", "<<'MEM'\nMemTotal: 600000 kB\nMEM")
        shell = 'set -eu\nbusybox() { printf "%s\\n" "$*"; }\n' + code
        command = f"nit_optional_kib={needed}\nnit_space {fs} 4096 {current // 4} {free // 4}"
        return sp.run(["/bin/sh", "-ec", shell + command], env={"PATH": "/missing"},
                      text=True, capture_output=True, check=True, timeout=5)

    def test_only_raise_small_tmpfs(self):
        for result in (self.simulate(100), self.simulate(150000, "ext4"),
                       self.simulate(400000, current=450000)):
            self.assertEqual(result.stdout, "")
        result = self.simulate(150000)
        self.assertEqual(result.stdout, "mount -t tmpfs -o remount,size=246384k tmpfs /\n")
        self.assertFalse(result.stderr)

    def test_room_for_running_programs(self):
        result = self.simulate(500000)
        self.assertEqual(result.stdout, "mount -t tmpfs -o remount,size=390000k tmpfs /\n")
        self.assertIn("may not fit", result.stderr)

    def test_no_quota_change_for_non_offline_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "boot").mkdir()
            entry = work / "boot/init"
            entry.write_bytes(b"")
            image.finish_init(work, live=False)
            self.assertEqual(entry.read_bytes(), (root / "boot/start").read_bytes())
            entry.write_bytes(b"")
            image.finish_init(work, live=True, optional_bytes=1025)
            script = entry.read_bytes()
            self.assertTrue(script.startswith(b"nit_optional_kib=2\n"))
            self.assertTrue(script.endswith((root / "boot/start-live").read_bytes()))
            self.assertIn(b'if [ "$$" = 1 ]', script)
            for value in (1 << 31, -1, "bad"):
                with self.assertRaises(ValueError):
                    image.finish_init(work, live=True, optional_bytes=value)
            self.assertEqual(entry.read_bytes(), script)


if __name__ == "__main__":
    unittest.main()
