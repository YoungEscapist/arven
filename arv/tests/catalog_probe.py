#!/usr/bin/env python3
"""Check exact candidate probing without a Nix installation or a package store."""
import json
from pathlib import Path
import runpy
import subprocess as sp
import sys
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "catalog/probe.py"
MODULE = runpy.run_path(str(SCRIPT))
probe = MODULE["probe"]
local = MODULE["local"]
REV = "a" * 40
SOURCE = "/nix/store/" + "0" * 32 + "-source"
OUTPUT = "/nix/store/" + "1" * 32 + "-example-1.0"


class Probe(unittest.TestCase):
    def setUp(self):
        self.pin = self.enterContext(patch.object(local, "pinned_source", return_value=(REV, SOURCE)))
        self.invoke = self.enterContext(patch.object(local, "invoke"))

    def test_one_restricted_evaluation_preserves_distinct_results(self):
        arm, x86 = local.SYSTEMS
        names = ["z", "A", "other"]
        rows = [[arm, "A", "missing", None, None],
                [arm, "other", "not-package", None, None],
                [arm, "z", "unavailable", None, None],
                [x86, "A", "unsupported", None, None],
                [x86, "other", "evaluated", "1.0-rc_2+3", OUTPUT],
                [x86, "z", "evaluated", "2", OUTPUT]]
        self.invoke.return_value = json.dumps(rows).encode()
        self.assertEqual(probe(names), {"revision": REV, "rows": rows})
        self.pin.assert_called_once_with()
        expr = str(SCRIPT.with_suffix(".nix"))
        self.invoke.assert_called_once_with(
            "nix", "--extra-experimental-features", "nix-command", "--store", "dummy://",
            "--offline", "eval", "--read-only", "--restrict-eval", "--option", "allowed-uris", "",
            "--option", "allow-import-from-derivation", "false", "-I", SOURCE, "-I", expr,
            "--json", "--file", expr, "--argstr", "source", SOURCE,
            "--argstr", "namesJSON", '["A","other","z"]', "rows")

    def test_names_checked_before_nix(self):
        for names in ([], ["a", "a"], ["-option"], ["_name"], ["one.two"], ["a\nb"], ["пример"],
                      ["a" * 129], [str(i) for i in range(17)]):
            with self.subTest(names=names), self.assertRaises(ValueError):
                probe(names)
        self.pin.assert_not_called()
        self.invoke.assert_not_called()
        names = ["a" * 128, *[f"Pkg_{i}-A" for i in range(15)]]
        rows = [[s, n, "missing", None, None] for s in local.SYSTEMS for n in sorted(names)]
        self.invoke.return_value = json.dumps(rows).encode()
        self.assertEqual(probe(names)["rows"], rows)

    def test_unsupported_outputs_are_not_exposed(self):
        for version, path in (("", OUTPUT), ("1" * 129, OUTPUT), ("1\tbad", OUTPUT),
                              ("1", "/tmp/file"), ("1", OUTPUT + "/bin"), ("1", OUTPUT + "\n")):
            with self.subTest(version=version, path=path):
                arm, x86 = local.SYSTEMS
                other = [x86, "pkg", "evaluated", "1", OUTPUT]
                self.invoke.return_value = json.dumps([[arm, "pkg", "evaluated", version, path], other]).encode()
                self.assertEqual(probe(["pkg"])["rows"], [[arm, "pkg", "unsupported", None, None], other])

    def test_malformed_or_partial_response_fails_the_whole_probe(self):
        arm, x86 = local.SYSTEMS
        first = [arm, "pkg", "evaluated", "1", OUTPUT]
        last = [x86, "pkg", "missing", None, None]
        for rows in (None, {}, [first], [last, first], [first, first], [first, last, last],
                     [first, last + ["extra"]], [first, [x86, "other", "missing", None, None]],
                     [first, [x86, "pkg", "missing", "1", OUTPUT]],
                     [first, [x86, "pkg", "unknown", None, None]],
                     [first, [x86, "pkg", "evaluated", 1, OUTPUT]]):
            self.invoke.return_value = json.dumps(rows).encode()
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                probe(["pkg"])

    def test_evaluator_failures_are_not_package_statuses(self):
        self.invoke.side_effect = sp.CalledProcessError(1, ["nix"])
        with self.assertRaises(sp.CalledProcessError):
            probe(["pkg"])
        self.invoke.assert_called_once()
        self.pin.side_effect = ValueError("unavailable source")
        with self.assertRaisesRegex(ValueError, "unavailable source"):
            probe(["pkg"])
        self.invoke.assert_called_once()

    def test_cli_has_no_partial_output(self):
        result = sp.run([sys.executable, SCRIPT, "lib", "lib"], capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"duplicate", result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
