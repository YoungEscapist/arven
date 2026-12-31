#!/usr/bin/env python3
"""Turn the checked-in VM tour into one self-contained, offline HTML file."""
import argparse
import base64
import hashlib
import os
from pathlib import Path
import tempfile

import personal


DOCS = Path(__file__).resolve().parents[1] / "docs"
SCREENS = ("desktop", "files", "review", "install", "unlock")


def render(*, installer=False):
    screens, page = SCREENS, "workstation-tour.ru.html"
    if installer:
        from workstation_release import TUI_SCREENS
        screens = tuple("tui/" + Path(name).stem for name in TUI_SCREENS)
        page = "installer-tour.ru.html"
    text = (DOCS / page).read_text()
    for name in screens:
        key = f"results/workstation-7.4/{name}.png"
        picture = DOCS / key
        if picture.is_symlink() or not 0 < picture.stat().st_size <= 1 << 20 or text.count(key) != 1:
            raise ValueError(f"unexpected tour asset: {key}")
        raw = picture.read_bytes()
        if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"invalid screenshot: {key}")
        text = text.replace(key, "data:image/png;base64," + base64.b64encode(raw).decode("ascii"))
    if text.count('src="') != len(screens) or "results/workstation-7.4/" in text:
        raise ValueError("unexpected external content")
    return text.replace("img-src 'self' data:", "img-src data:").encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path)
    parser.add_argument("--installer", action="store_true", help="use the interactive setup walkthrough")
    args = parser.parse_args()
    parent = args.output.parent.resolve(strict=True)
    if not os.getuid() or not os.geteuid():
        parser.error("run as an ordinary user")
    if (args.output.suffix != ".html" or os.path.lexists(args.output)
            or any(parent.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix"))):
        parser.error("choose a new local HTML file")
    data = render(installer=args.installer)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".nx-tour-") as tmp:
        staged = Path(tmp) / "tour.html"
        staged.write_bytes(data)
        staged.chmod(0o400)
        personal.publish(staged, args.output)
    print(f"{hashlib.sha256(data).hexdigest()}  {args.output}")


if __name__ == "__main__":
    main()
