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

    def test_one_verified_index_with_bounded_probes_and_cache_calls(self):
        names = [f"n{i}" for i in range(128)]
        probes, checked = [], []

        def probe(command, **_):
            batch = command[3:]
            self.assertLessEqual(len(batch), 16)
            probes.append(batch)
            rows = sample(*batch)
            for row in rows:
                row[-1] += "-" + row[0] + "-" + row[1]
            return payload(rows)

        def cache(_image, paths):
            self.assertLessEqual(len(paths), 32)
            checked.extend(paths)
            return {path: ("verified", "3", "24") for path in paths}

        with patch.object(resolve.local_index, "known", return_value=(revision, {})) as known, \
                patch.object(resolve.sp, "check_output", side_effect=probe), \
                patch.object(resolve, "cache_status", side_effect=cache):
            complete, rows = resolve.details(image, names, None, no_nix=False, cache=True, personal=True)
            known.assert_called_once_with(image, set(names))
            self.assertTrue(complete)
            self.assertEqual([name for batch in probes for name in batch], names)
            self.assertEqual(len(set(checked)), 256)
            self.assertEqual([(row[0], row[2]) for row in rows], [(n, s) for n in names for s in (x86, arm)])
            with self.assertRaises(ValueError):
                resolve.inspect(image, names[:17], None, no_nix=True)
            with self.assertRaises(ValueError):
                resolve.details(image, [*names, "excess"], None, no_nix=True, personal=True)

    def test_aliases_share_one_cache_check(self):
        checked = f"{source}\tverified\t7\t2000\n".encode()
        with patch.object(resolve.sp, "run") as run:
            run.return_value = resolve.sp.CompletedProcess([], 0, stdout=checked)
            result = resolve.cache_status(image, [source, source])
            self.assertEqual(result, {source: ("verified", "7", "2000")})
            self.assertEqual(run.call_args.args[0].count(source), 1)
        with patch.object(resolve.sp, "run") as run:
            self.assertEqual(resolve.cache_status(image, []), {})
            run.assert_not_called()

    def test_cache_response_validation(self):
        good = f"{source}\tverified\t7\t2000\n".encode()
        for code, data in [(1, good), (0, good * 2), (0, good.replace(b"verified", b"missing-archive")),
                           (0, good.replace(b"2000", b"2001")), (0, good.replace(b"\t7\t", b"\t4097\t")),
                           (0, good.replace(b"example", b"another")), (0, b""), (2, good),
                           (1, good.replace(b"verified", b"missing-metadata"))]:
            with patch.object(resolve.sp, "run", return_value=resolve.sp.CompletedProcess([], code, stdout=data)):
                with self.assertRaises(ValueError):
                    resolve.cache_status(image, [source])

    def test_partial_catalogue_conflict(self):
        signed = {(x86, "example"): ("2", source)}
        with patch.object(resolve.local_index, "known", return_value=(revision, signed)), \
                patch.object(resolve.sp, "check_output", return_value=payload(sample("example"))):
            with self.assertRaisesRegex(ValueError, "conflicting"):
                resolve.inspect(image, ["example"], None, no_nix=False)


if __name__ == "__main__":
    unittest.main()
