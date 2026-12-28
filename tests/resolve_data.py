#!/usr/bin/env python3
"""Check the read-only attribute probe and merging signed rows."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import image  # noqa: E402
import resolve  # noqa: E402


x86, arm = resolve.local_index.TARGETS
revision = "f" * 40
source = "/nix/store/" + "a" * 32 + "-example-1.0"


def sample(*names):
    return [[s, n, "evaluated", "1.0", source] for s in (arm, x86) for n in sorted(names)]


def payload(rows, rev=revision):
    return json.dumps(dict(revision=rev, rows=rows)).encode()


class Data(unittest.TestCase):
    def test_interpret_evaluated_and_nonpackages(self):
        for state in resolve.NEGATIVE:
            rows = sample("example")
            rows[1][2:] = [state, None, None]
            data = resolve.decode(payload(rows), revision, ["example"])
            self.assertEqual(data[(arm, "example")], ("evaluated", "1.0", source))
            self.assertEqual(data[(x86, "example")], (state, None, None))

    def test_entire_batch_or_error(self):
        rows = sample("example")
        for raw in (payload(rows, "a" * 40), b"[]", b"{", payload(rows[::-1]),
                    payload(rows[:-1]), payload(rows * 2), payload(sample("foreign")), b"x" * 65537):
            with self.assertRaises(ValueError):
                resolve.decode(raw, revision, ["example"])
        for bad in (["unknown", None, None], ["missing", "1.0", source], ["signed", "1.0", source],
                    ["evaluated", "1.0", source + "/script"], ["evaluated", "v\n2", source],
                    ["evaluated", "1", None], ["unavailable", "-", "-"], [["missing"], None, None]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                resolve.decode(payload(rows[:1] + [[x86, "example", *bad]]), revision, ["example"])

    def test_signed_groups_survive_single_evaluation(self):
        signed = {(s, "known"): ("1", source) for s in (arm, x86)}
        rows = sample("new", "lib")
        rows[0][2:] = rows[2][2:] = ["not-package", None, None]
        with patch.object(resolve.local_index, "known", return_value=(revision, signed)), \
                patch.object(resolve.sp, "check_output", return_value=payload(rows)) as run:
            complete, result = resolve.inspect(image, ["known", "new", "lib", "busybox"], None, no_nix=False)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-2:], ["new", "lib"])
        self.assertFalse(complete)
        self.assertEqual([x.split("\t")[3] for x in result],
                         ["signed"] * 2 + ["evaluated"] * 2 + ["not-package"] * 2 + ["bootstrap"] * 2)

    def test_partial_catalogue_conflict(self):
        signed = {(x86, "example"): ("2", source)}
        with patch.object(resolve.local_index, "known", return_value=(revision, signed)), \
                patch.object(resolve.sp, "check_output", return_value=payload(sample("example"))):
            with self.assertRaisesRegex(ValueError, "conflicting"):
                resolve.inspect(image, ["example"], None, no_nix=False)


if __name__ == "__main__":
    unittest.main()
