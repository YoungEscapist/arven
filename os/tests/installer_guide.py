"""Keep the offline handoff in sync with the shots shown in the installer guide."""
import argparse
import base64
from html.parser import HTMLParser
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import workstation_release as release  # noqa: E402
import workstation_tour as tour  # noqa: E402


class Guide(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = []
        self.tabs = set()
        self.captions = 0
        self.limit = None
        self.offline = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        assert "href" not in values
        if tag != "img":
            assert "src" not in values
        if tag == "img":
            prefix, payload = values["src"].split(",", 1)
            assert prefix == "data:image/png;base64" and values["alt"].strip()
            assert ("hidden" in values) == bool(self.images)
            self.images.append(base64.b64decode(payload, validate=True))
            self.tabs.add(values["data-tab"].strip())
        elif tag == "article":
            assert ("hidden" in values) == bool(self.captions)
            self.captions += 1
        elif tag == "progress":
            self.limit = int(values["max"])
        elif tag == "meta" and values.get("http-equiv") == "Content-Security-Policy":
            rules = {rule.strip() for rule in values["content"].split(";")}
            self.offline = {"default-src 'none'", "img-src data:"} <= rules


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, help="compare a rendered guide with the source")
    args = parser.parse_args()
    page = tour.render(installer=True)
    if args.file is not None:
        assert args.file.read_bytes() == page, "the offline file differs from the current guide"
    guide = Guide()
    guide.feed(page.decode("utf-8"))
    guide.close()
    assert guide.offline and "" not in guide.tabs
    assert guide.limit == guide.captions == len(guide.tabs) == len(release.TUI_SCREENS)
    assert guide.images == [(release.ASSETS / "tui" / file).read_bytes() for file in release.TUI_SCREENS]
    print(f"PASS {guide.limit} ordered QEMU screenshots, captions and offline content policy")


if __name__ == "__main__":
    main()
