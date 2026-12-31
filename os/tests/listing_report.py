"""Verify the shipped table and its self-contained comparison without running QEMU."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import listing_report as report  # noqa: E402


class PublishedListings(unittest.TestCase):
    def setUp(self):
        self.raw = report.TABLE.read_text(encoding="ascii")

    def test_published_results(self):
        data = report.read_samples(self.raw)
        self.assertEqual(len(data), 504)
        stats, wins = report.summary(data, 8192)
        self.assertEqual(wins, 42)
        self.assertEqual(report.number(stats["uutils"][0]), "6,866")
        self.assertEqual(report.number(stats["busybox"][1]), "24,414")
        self.assertEqual(stats["busybox"][2], 1744)
        self.assertEqual(report.summary(data, 512)[1], 4)
        self.assertEqual(report.summary(data, 1024)[1], 36)
        documented = (ROOT / "docs/uutils-checks.ru.md").read_text(encoding="utf-8")
        self.assertIn("\n".join(report.markdown(data)), documented)
        html = report.render(data)
        self.assertEqual(html.count('class="row"'), 18)
        self.assertEqual(html.count('class="series uutils"'), 18)
        self.assertIn("21,653", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("<!--CHART-->", html)

    def test_reject_incomplete_reordered_or_modified_table(self):
        rows = self.raw.splitlines()
        for bad in [rows[:-1], [*rows, rows[-1]], [rows[0], rows[2], rows[1], *rows[3:]],
                    [rows[0], rows[1] + "\t1", *rows[2:]]]:
            with self.assertRaises(ValueError):
                report.read_samples("\n".join(bad))
        for value in ("0", "-1", "not-a-number", str(2**63)):
            wrong = rows[1].rsplit("\t", 1)[0] + "\t" + value
            with self.assertRaises(ValueError):
                report.read_samples("\n".join([rows[0], wrong, *rows[2:]]))


if __name__ == "__main__":
    unittest.main()
