#!/usr/bin/env python3
"""Check the Fastfetch artwork and offline input rules without a guest store."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import workstation_fastfetch as fetch


class FastfetchInputs(unittest.TestCase):
    def test_logo(self):
        profile = json.loads((fetch.ASSETS / "config.jsonc").read_text(encoding="utf-8"))
        logo = profile["logo"]
        self.assertEqual(logo["type"], "file")
        self.assertEqual(logo["source"], "/etc/xdg/fastfetch/arven.txt")
        rows = (fetch.ASSETS / "arven.txt").read_text(encoding="utf-8").splitlines()
        colors = set(re.findall(r"\$(\d)", "\n".join(rows)))
        self.assertEqual(colors, set(logo["color"]))
        self.assertEqual(len(set(logo["color"].values())), 3)
        self.assertLessEqual(len(rows), 20)
        for row in rows:
            # Only glyphs in the 8x16 Terminus console font.
            self.assertRegex(row, r"^ *(?:\$[123][ ▀▄█▌▐]+)+$")
            width = len(re.sub(r"\$[123]", "", row))
            self.assertLessEqual(width + logo["padding"]["right"], 42)

    def test_offline_paths_and_pins(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ARVEN_FASTFETCH_STORE=tmp):
            paths = fetch.PROGRAM.artifacts()
            self.assertEqual(paths["fastfetch"], Path(tmp) / fetch.PACKAGE / "bin/fastfetch")
            with self.assertRaisesRegex(ValueError, "make fastfetch-inputs"):
                fetch.PROGRAM.verified("fastfetch", paths["fastfetch"])
            for name, path in paths.items():
                if name != "fastfetch":
                    self.assertEqual(path, Path(tmp) / fetch.GLIBC / "lib" / name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(bytes(fetch.PROGRAM.inputs[name][1]))
                with self.assertRaisesRegex(ValueError, "wrong Fastfetch input digest"):
                    fetch.PROGRAM.verified(name, path)

    def test_stage_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(type(fetch.PROGRAM), "stage", autospec=True) as stage:
                fetch.stage(root)
                stage.assert_called_once_with(fetch.PROGRAM, root)
            for name in ("arven.txt", "config.jsonc"):
                target = root / "etc/xdg/fastfetch" / name
                self.assertEqual(target.read_bytes(), (fetch.ASSETS / name).read_bytes())
                self.assertEqual(target.stat().st_mode & 0o777, 0o644)
            self.assertFalse((root / "home").exists())


if __name__ == "__main__":
    unittest.main()
