"""Read and operate a Linux 7.4 VGA console over the diagnostic QMP monitor."""

from pathlib import Path
import subprocess
import tempfile
import time

import console_text
from diagnostic_screen import Frame, Monitor


ROOT = Path(__file__).resolve().parents[1]
_FONT_ARCHIVE = ROOT / "build/linux74/linux-7.4.tar.xz"
_FONT_MEMBER = "linux-7.4/lib/fonts/font_8x16.c"

_PUNCTUATION = {
    " ": "spc", ".": "dot", "-": "minus", "/": "slash", ",": "comma",
    "=": "equal", "[": "bracket_left", "]": "bracket_right", "\\": "backslash",
    ";": "semicolon", "'": "apostrophe", "`": "grave_accent",
}
_SHIFTED = dict(zip("~!@#$%^&*()_+{}|:\"<>?", "`1234567890-=[]\\;',./", strict=True))


def font(work: Path, source: Path | None = None) -> dict[bytes, str]:
    """Read both stock Linux consoles and installed Workstations with Terminus."""
    vga = _vga_font(work, source)
    try:
        # Keep older media testable on hosts without the optional PSF.
        terminus = console_text.load_installer_font()
    except FileNotFoundError:
        return vga
    if any(vga[key] != terminus[key] for key in vga.keys() & terminus.keys()):
        raise ValueError("ambiguous glyph in VGA and Terminus consoles")
    return vga | terminus


def _vga_font(work: Path, source: Path | None) -> dict[bytes, str]:
    """Load VGA8x16 from a supplied C source or from the local Linux 7.4 tarball."""
    if source is not None:
        return console_text.load_font(source)
    with tempfile.TemporaryDirectory(dir=work) as temporary:
        path = Path(temporary) / "font_8x16.c"
        with path.open("wb") as stream:
            subprocess.run(
                ["tar", "-xOJf", str(_FONT_ARCHIVE), "--occurrence", "--", _FONT_MEMBER],
                check=True, stdout=stream,
            )
        return console_text.load_font(path)


class Console:
    """Operate a caller-owned guest process and monitor in a private work directory."""

    def __init__(
        self, proc: subprocess.Popen, monitor: Monitor, font: dict[bytes, str], work: Path,
    ):
        self.proc = proc
        self.monitor = monitor
        self.font = font
        self.work = Path(work)
        self._frame: Frame | None = None

    def text(self) -> str:
        """Capture and read the current screen."""
        self._frame = self.monitor.screen()
        return console_text.read(self._frame, self.font)

    def wait(self, needle: str, timeout=40) -> str:
        """Wait for a visible marker and return the screen text that contains it."""
        deadline = time.monotonic() + timeout
        try:
            while True:
                result = self.proc.poll()
                if result is not None:
                    raise RuntimeError(f"guest exited with status {result} while waiting for {needle!r}")
                if needle in (screen := self.text()):
                    return screen
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"console timed out after {timeout:g}s waiting for {needle!r}")
                time.sleep(min(0.25, remaining))
        except Exception as error:
            if self._frame is not None:
                path = self.work / "last.png"
                try:
                    self._frame.save(path)
                except OSError as save_error:
                    error.add_note(f"Could not save final console frame: {save_error}")
                else:
                    error.add_note(f"Last console frame: {path}")
            error.add_note(f"Console marker: {needle!r}")
            raise

    def type_text(self, text: str):
        """Type printable US-ASCII without submitting the field."""
        if any(not " " <= char <= "~" for char in text):
            raise ValueError("expected one line of printable ASCII")
        for char in text:
            shift = char in _SHIFTED or "A" <= char <= "Z"
            base = _SHIFTED.get(char, char.lower())
            key = _PUNCTUATION.get(base, base)
            if shift:
                self.monitor.key(key, shift=True)
            else:
                self.monitor.key(key)

    def line(self, text: str):
        """Type a line of printable US-ASCII and press Enter."""
        self.type_text(text)
        self.monitor.key("ret")

    def snapshot(self, stem: str):
        """Save a PNG and its OCR text from the same frame."""
        if stem in {"", ".", ".."} or Path(stem).name != stem:
            raise ValueError("expected a simple snapshot name")
        screen = self.text()
        self._frame.save(self.work / (stem + ".png"))
        (self.work / (stem + ".txt")).write_text(screen, encoding="utf-8")
