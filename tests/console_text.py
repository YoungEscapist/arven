"""Read printable ASCII from an unscaled Linux VGA8x16 console frame."""

from pathlib import Path
import re

from diagnostic_screen import Frame


GLYPH_WIDTH = 8
GLYPH_HEIGHT = 16
_UNDERLINE_CURSOR = bytes(13) + b"\xff\xff\0"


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
