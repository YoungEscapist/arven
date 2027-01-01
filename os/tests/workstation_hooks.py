#!/usr/bin/env python3
"""Check optional installer hooks and the guest volume lifecycle without a disk."""
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import console_install as installer


class WorkstationScripts(unittest.TestCase):
    def test_require_exact_slots(self):
        for name, slots in installer.HOOKS.items():
            body = (installer.BOOT / name).read_text()
            for slot in slots:
                marker = f"@WORKSTATION_{slot.upper()}@\n"
                for variant in ("", marker * 2, "    " + marker, "@WORKSTATION_UNKNOWN@\n"):
                    bad = body.replace(marker, variant)
                    with self.subTest(script=name, slot=slot, change=variant):
                        with self.assertRaisesRegex(ValueError, "workstation slots"):
                            installer.hooks(bad, name, True)
        with self.assertRaisesRegex(ValueError, "workstation slots"):
            installer.hooks("@WORKSTATION_SAVED@\n@WORKSTATION_CLOSE@\n", "final", True)

    def test_all_console_variants(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            for workstation, serial in ((True, False), (False, False), (False, True)):
                for first in (False, True):
                    for name in installer.HOOKS:
                        installer.script(folder, name, name, serial, first=first, workstation=workstation)
                        sp.run(["sh", "-n", folder / name], check=True)
                        content = (folder / name).read_text()
                        self.assertNotIn("@WORKSTATION_", content)
                        if not workstation:
                            for text in ("cryptsetup", "volume-status", "/bin/desktop", "net status"):
                                self.assertNotIn(text, content)
                    console = (folder / "console").read_text()
                    self.assertEqual("/bin/first-review" in console, first)
                    self.assertEqual("/dev/ttyS0" in console, serial)
                    if workstation:
                        self.assertLess(console.index("/bin/desktop"), console.index("exec /bin/sh -i"))
                        if first:
                            self.assertLess(console.index("first-review"), console.index("/bin/desktop"))

    def test_volume_order(self):
        def script(name):
            return installer.hooks((installer.BOOT / name).read_text(), name, True)
        start = script("start")
        self.assertLess(start.index("/bin/crypto-drivers"), start.index("/bin/volume-status start"))
        self.assertLess(start.index("/bin/volume-status start"), start.index("/bin/console-setup"))
        final = script("final")
        order = ["busybox umount", "if test -f /run/nx-mapped", 'test "$failed" = 0 && /bin/cryptsetup close',
                 'busybox sync || failed=1\nif test "$failed" = 0; then',
                 "if test -f /run/nx-save; then /bin/volume-status done || exit 1; fi",
                 "Arven Linux shutdown complete."]
        self.assertEqual(final.count("/bin/volume-status done"), 1)
        self.assertEqual(final.count("/bin/cryptsetup close"), 1)
        offsets = [final.index(token) for token in order]
        self.assertEqual(offsets, sorted(offsets))


if __name__ == "__main__":
    unittest.main()
