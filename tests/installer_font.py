"""Small, local checks for the staged console font and OCR loader."""

from pathlib import Path
import gzip
import sys
import string
import tempfile
import unittest
from unittest.mock import patch
import os

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import installer_font
import console_text


class InstallerFontTests(unittest.TestCase):
    def test_ocr_glyph_set(self):
        try:
            source = installer_font._source_path()
        except FileNotFoundError:
            self.skipTest("Terminus font package is not installed")
        font = console_text.load_installer_font(source)
        available = set(font.values())
        required = string.printable[:95] + "▀▄█▌▐▓▒░■○◆▶•·→←↑↓Ёё"
        self.assertEqual("".join(char for char in required if char not in available), "")
        raw = gzip.decompress(source.read_bytes())
        offset = 4 + 256 * 16
        codepoints = set()
        for _ in range(256):
            while True:
                value = int.from_bytes(raw[offset:offset + 2], "little")
                offset += 2
                if value == 0xFFFF:
                    break
                if value != 0xFFFE:
                    codepoints.add(chr(value))
        self.assertIn("►", codepoints)  # Alias of ▶ on the same raster glyph.

    def test_package_picker_text_and_mixed_console_font(self):
        try:
            source = installer_font._source_path()
        except FileNotFoundError:
            self.skipTest("Terminus font package is not installed")
        aliases = {}
        console_text.load_installer_font(source, aliases=aliases)
        for name in ("package_picker.rs", "package_screen.rs"):
            code = (ROOT / "system" / name).read_text().split("#[cfg(test)]", 1)[0]
            self.assertEqual({c for c in code if not c.isascii() and c not in aliases}, set())
        if vga := os.environ.get("CONSOLE_FONT"):
            import console_guest
            combined = console_guest.font(ROOT, Path(vga))
            self.assertEqual(combined, console_text.load_font(Path(vga)) | console_text.load_installer_font(source))

    def test_stage_writes_verified_uncompressed_psf(self):
        try:
            source = installer_font._source_path()
        except FileNotFoundError:
            self.skipTest("Terminus font package is not installed")
        expected = gzip.decompress(source.read_bytes())
        with tempfile.TemporaryDirectory() as temporary:
            result = installer_font.stage(Path(temporary))
            self.assertEqual(result.relative_to(temporary), installer_font.DESTINATION)
            self.assertEqual(result.read_bytes(), expected)
            self.assertEqual(result.read_bytes()[:4], b"\x36\x04\x02\x10")

    def test_old_vga_loader_remains_unchanged(self):
        self.assertTrue(callable(console_text.load_font))
        with self.assertRaises(FileNotFoundError):
            console_text.load_installer_font(Path("/no/such/terminus-font.psf.gz"))

    def test_terminus_psf_override(self):
        try:
            source = installer_font._source_path()
        except FileNotFoundError:
            self.skipTest("Terminus font package is not installed")
        with patch.dict(os.environ, {"TERMINUS_PSF": str(source)}):
            self.assertEqual(installer_font._source_path(), source)
            self.assertTrue(console_text.load_installer_font())


if __name__ == "__main__":
    unittest.main()
