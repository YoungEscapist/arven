"""Read printable ASCII from an unscaled Linux VGA8x16 console frame."""

from pathlib import Path
import os
import gzip
import glob
import re

from diagnostic_screen import Frame


GLYPH_WIDTH = 8
GLYPH_HEIGHT = 16
_UNDERLINE_CURSOR = bytes(13) + b"\xff\xff\0"
_INSTALLER_FONT_GLOB = "/nix/store/*-terminus-font-4.49.1/share/consolefonts/ter-u16n.psf.gz"
_INSTALLER_PREFERRED = set("▀▄█▌▐▓▒░■○◆►▶•·→←↑↓Ёё")


def load_font(path: Path) -> dict[bytes, str]:
    """Build a glyph lookup from a local Linux lib/fonts/font_8x16.c."""
    source = re.sub(r"/\*.*?\*/|//[^\n]*", "", Path(path).read_text(), flags=re.S)
    initializer = re.search(
        r"\bfontdata_8x16\s*=\s*\{\s*\{[^}]*\}\s*,\s*\{([^}]*)\}", source
    )
    if initializer is None:
        raise ValueError("expected the Linux fontdata_8x16 initializer")
    data = initializer[1]
    if not re.fullmatch(r"(?:\s*0x[0-9a-fA-F]{2}\s*,){4096}\s*", data):
        raise ValueError("expected 256 VGA glyphs of 16 bytes each")
    glyphs = bytes(int(value, 16) for value in re.findall(r"0x[0-9a-fA-F]{2}", data))
    return {
        glyphs[code * GLYPH_HEIGHT:(code + 1) * GLYPH_HEIGHT]: chr(code)
        for code in range(32, 127)
    }


def load_installer_font(path: Path | None = None, *, aliases: dict[str, str] | None = None) -> dict[bytes, str]:
    """Load the installer’s 256-glyph Terminus 8x16 font when requested.

    The source is intentionally discovered lazily, so OCR for the old VGA font
    continues to work on machines that do not have Terminus installed.
    """
    if path is None:
        configured = os.environ.get("TERMINUS_PSF")
        if configured:
            path = Path(configured)
        else:
            candidates = sorted(glob.glob(_INSTALLER_FONT_GLOB))
            if not candidates:
                raise FileNotFoundError("Terminus ter-u16n.psf.gz is not installed")
            path = Path(candidates[0])
    raw = gzip.decompress(Path(path).read_bytes())
    if len(raw) < 4 or raw[:2] != b"\x36\x04":
        raise ValueError("expected a PSF1 console font")
    mode, height = raw[2], raw[3]
    if height != GLYPH_HEIGHT or mode & 1:
        raise ValueError("expected a 256-glyph 8x16 PSF1 font")
    if not mode & 2:
        raise ValueError("expected a PSF1 font with a Unicode table")
    glyph_count = 256
    data_end = 4 + glyph_count * height
    if len(raw) <= data_end:
        raise ValueError("missing PSF1 Unicode table")

    equivalents: dict[str, bytes] = {}
    result: dict[bytes, str] = {}
    scores: dict[bytes, int] = {}
    offset = data_end
    for code in range(glyph_count):
        glyph = raw[4 + code * height:4 + (code + 1) * height]
        candidates: list[str] = []
        while offset + 1 < len(raw):
            value = int.from_bytes(raw[offset:offset + 2], "little")
            offset += 2
            if value == 0xFFFF:
                break
            if value == 0xFFFE:  # Start of a multi-codepoint sequence.
                continue
            char = chr(value)
            if char.isprintable():
                candidates.append(char)
        else:
            raise ValueError("truncated PSF1 Unicode table")
        if aliases is not None:
            equivalents.update({char: glyph for char in candidates})
        for char in candidates:
            score = 3 if char in _INSTALLER_PREFERRED else 2 if " " <= char <= "~" else 1
            if score > scores.get(glyph, 0):
                result[glyph] = char
                scores[glyph] = score
    if aliases is not None:
        # Cyrillic and Latin lookalikes can share a bitmap. Match expected
        # strings to the exact glyphs, without guessing their language.
        for char, glyph in equivalents.items():
            aliases[char] = result[glyph]
    return result


def _glyph(frame: Frame, start: int, stride: int) -> bytes | None:
    # The last scanline of every printable ASCII glyph in VGA8x16 is blank.
    bottom = start + (GLYPH_HEIGHT - 1) * stride
    background = frame.pixels[bottom:bottom + 3]
    foreground = None
    glyph = bytearray()
    for base in range(start, start + GLYPH_HEIGHT * stride, stride):
        bits = 0
        for offset in range(base, base + GLYPH_WIDTH * 3, 3):
            pixel = frame.pixels[offset:offset + 3]
            bits <<= 1
            if pixel != background:
                if foreground is None:
                    foreground = pixel
                elif foreground != pixel:
                    return None
                bits |= 1
        glyph.append(bits)
    return bytes(glyph)


def read(frame: Frame, font: dict[bytes, str]) -> str:
    """Return console rows, using U+FFFD for cells outside the ASCII font.

    Keep leading spaces and blank rows in the grid, and trim right padding and
    trailing blank rows. Ignore partial cells and the console underline cursor.
    """
    stride = frame.width * 3
    lines = []
    for y in range(0, frame.height - GLYPH_HEIGHT + 1, GLYPH_HEIGHT):
        chars = []
        for x in range(0, frame.width - GLYPH_WIDTH + 1, GLYPH_WIDTH):
            glyph = _glyph(frame, y * stride + x * 3, stride)
            if glyph == _UNDERLINE_CURSOR:
                chars.append(" ")
            elif glyph is None:
                chars.append("\ufffd")
            else:
                chars.append(font.get(glyph, "\ufffd"))
        lines.append("".join(chars).rstrip(" "))
    return "\n".join(lines).rstrip("\n")
