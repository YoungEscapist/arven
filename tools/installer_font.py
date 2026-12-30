"""Stage the compact Terminus font used by the text installer."""

from __future__ import annotations

import gzip
import hashlib
import os
from pathlib import Path


SOURCE_GLOB = "/nix/store/*-terminus-font-4.49.1/share/consolefonts/ter-u16n.psf.gz"
SOURCE_SHA256 = "0cd74e08b46b8a0cc19cc4c62e9bb4619853f56c9ed788037a8587864c6f8480"
DESTINATION = Path("etc/nixith/setup.psf")


def _source_path() -> Path:
    configured = os.environ.get("TERMINUS_PSF")
    if configured:
        return Path(configured)
    matches = sorted(Path("/").glob(SOURCE_GLOB.lstrip("/")))
    if not matches:
        raise FileNotFoundError(f"Terminus source not found: {SOURCE_GLOB}")
    return matches[0]


def stage(root: Path) -> Path:
    """Verify and install the pinned 256-glyph Terminus 8x16 PSF font."""
    source = _source_path()
    compressed = source.read_bytes()
    digest = hashlib.sha256(compressed).hexdigest()
    if digest != SOURCE_SHA256:
        raise ValueError(f"unexpected Terminus source SHA-256: {digest}")
    raw = gzip.decompress(compressed)
    if raw[:4] != b"\x36\x04\x02\x10" or len(raw) < 4 + 256 * 16:
        raise ValueError("Terminus source is not the expected PSF1 8x16 font")
    target = Path(root) / DESTINATION
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    return target
