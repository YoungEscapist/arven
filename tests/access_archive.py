#!/usr/bin/env python3
"""Check the real menu archive offline and reject inconsistent newc contents."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import access_console as app  # noqa: E402
import access_details as details  # noqa: E402
from nixith_newc import records  # noqa: E402


class Archive(unittest.TestCase):
    def run_cli(self, *args, failure=False):
        with tempfile.TemporaryDirectory(prefix="access-offline-") as directory:
            p = sp.run([sys.executable, "-I", self.path, *args], cwd=directory, timeout=30,
                       stdin=sp.DEVNULL, capture_output=True,
                       env={"PATH": directory, "QEMU": directory + "/absent", "HOME": directory})
            self.assertEqual(list(Path(directory).iterdir()), [])
            self.assertEqual(p.returncode, 2 if failure else 0, p.stderr)
            if failure:
                self.assertFalse(p.stdout)
            else:
                self.assertFalse(p.stderr)
            return p.stdout

    def test_cli_no_emulator(self):
        for provider in app.PROVIDERS:
            with self.subTest(provider=provider):
                doas = provider == "doas-rs"
                source = "access-service.nith" if doas else "access-sudo.nith"
                self.assertEqual(self.run_cli("--source", "--provider", provider),
                                 (ROOT / "configs/console" / source).read_bytes())
                plan = self.run_cli("--plan", "--provider", provider)
                self.assertIn(b"boot -> access-test", plan)
                self.assertIn(b"Offline preview only", plan)
                self.assertIn(details.DOAS_RULE if doas else details.SUDO_RULE, plan)
                self.assertIn((details.SERVICE_PLAN if doas else details.CONTROLLER_PLAN).encode(), plan)
                self.assertEqual(b"nx-verifier" in plan, doas)
                self.assertEqual(b"nx-identity" in plan, doas)
                self.assertNotIn(b"visitor:", plan)
        for args in (("--plan", "--source"), ("--check", "--plan"), ("--source", "--tcg"),
                     ("--plan", "--tcg"), ("--provider", "sudo-rs", "--provider", "doas-rs"),
                     ("--provider", "../doas-rs"), ("--check", "--provider", "sudo-rs")):
            with self.subTest(combination=args):
                self.run_cli(*args, failure=True)

    def test_guest_must_match_provider_and_inputs(self):
        with zipfile.ZipFile(self.path) as archive:
            rows = app.validate(archive)
            for name in app.SCRIPTS:
                path = ROOT / "tools" / ("access_console.py" if name == "__main__.py" else name)
                self.assertEqual(archive.read(name), path.read_bytes())
            for provider in app.PROVIDERS:
                with self.subTest(provider=provider), ExitStack() as stack:
                    _, _, guest = app.load(archive, rows, stack, provider)
                    data = guest.read_bytes()
                    selected = details.read(data, provider)
                    self.assertEqual(selected.keys(), details.EXPECTED[provider].keys())
                    for other in (x for x in app.PROVIDERS if x != provider):
                        with self.assertRaises(ValueError):
                            details.read(data, other)
                    for key, _, start, end in records(data, 0):
                        if key is None or key not in selected:
                            continue
                        damaged = data[:start] + bytes([data[start] ^ 1]) + data[start + 1:]
                        with self.assertRaisesRegex(ValueError, "unexpected Access Lab contents"):
                            details.read(damaged, provider)
                    # Duplicate the first record without depending on its name or contents.
                    _, _, _, end = next(records(data, 0))
                    boundary = (end + 3) & ~3
                    with self.assertRaisesRegex(ValueError, "duplicate"):
                        details.read(data[:boundary] + data, provider)
                    with self.assertRaisesRegex(ValueError, "unexpected layer"):
                        details.read(data + bytes(512), provider)
                    with self.assertRaises(ValueError):
                        details.read(data[:-1], provider)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    Archive.path = parser.parse_args().archive.resolve(strict=True)
    unittest.main(argv=[sys.argv[0]])
