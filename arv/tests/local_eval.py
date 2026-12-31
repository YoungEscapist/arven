#!/usr/bin/env python3
"""Offline tests of the pinned, two-platform index producer."""
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "catalog/local.py"
SAMPLE = (ROOT / "catalog/small.tsv").read_bytes()
LOCAL = runpy.run_path(str(SCRIPT))


class LocalEvaluation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="nit local ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def cli(self, *args, env=None, prefix=(), reject=False):
        result = sp.run([*prefix, sys.executable, SCRIPT, *args], cwd=self.work, env=env,
                        capture_output=True, timeout=100)
        if reject:
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"")
            self.assertTrue(result.stderr)
            self.assertNotIn(b"Traceback", result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_existing_catalogue_is_reproduced_without_user_overrides(self):
        config = self.work / ".config/nixpkgs"
        overlays = config / "overlays"
        overlays.mkdir(parents=True)
        invalid = 'throw "an untrusted user override was evaluated"'
        (overlays / "test.nix").write_text(invalid)
        (config / "config.nix").write_text(invalid)
        (self.work / "default.nix").write_text(invalid)
        env = {**os.environ, "HOME": str(self.work), "XDG_CONFIG_HOME": str(config.parent),
               "NIX_PATH": f"nixpkgs={self.work}", "NIXPKGS_CONFIG": str(config / "config.nix"),
               "NIX_CONFIG": "store = invalid://\nallow-import-from-derivation = true",
               "NIX_STORE_DIR": str(self.work), "NIX_REMOTE": "invalid://"}
        before = set(self.work.rglob("*"))
        self.assertEqual(self.cli("tree", "hello", "fd", "jq", "ripgrep", "busybox", env=env), SAMPLE)
        self.assertEqual(set(self.work.rglob("*")), before)

    def test_new_names_have_sorted_platform_specific_paths(self):
        value = self.cli("which", "file")
        self.assertTrue(value.endswith(b"\n"))
        header, *rows = value.decode("ascii").splitlines()
        rev = json.loads((ROOT / "nixpkgs.json").read_bytes())["rev"]
        self.assertEqual(header, f"nit-index-v1\t{rev}\t4")
        expected = [("aarch64-linux", "file", "5.48", "cdyi7ihn3xnxyacpd6ksxhw80pabd0cb"),
                    ("aarch64-linux", "which", "2.25", "430hj9w175wgs5r33av5y1c4zdmyxgdw"),
                    ("x86_64-linux", "file", "5.48", "p9zabl20ylj6gcfmcg8mrpick7jsl1ag"),
                    ("x86_64-linux", "which", "2.25", "7pnv9ki1bgxwxgr7smw03x5diiii3c26")]
        self.assertEqual(rows, [f"{s}\t{n}\t{v}\t/nix/store/{h}-{n}-{v}" for s, n, v, h in expected])
        self.assertFalse(list(self.work.iterdir()))

    def test_reject_invalid_names_before_nix(self):
        for args in ([], [""], ["a", "a"], ["-i"], ["hello", "--system", "x86_64-linux"],
                     ["not.a.path"], ["a\nb"], ["hello\t2"], ["тест"], ["_name"],
                     ["a" * 129], [f"item{n}" for n in range(129)]):
            with self.subTest(args=args), patch.object(sp, "run") as process:
                with self.assertRaises(ValueError):
                    LOCAL["generate"](args)
                process.assert_not_called()
        self.cli("hello", "--index", "dummy", reject=True)

    def test_no_partial_output_for_unknown_or_non_package(self):
        self.cli("hello", "zzzz-no-such-nit-package-2026", reject=True)
        self.cli("hello", "lib", reject=True)
        self.assertFalse(list(self.work.iterdir()))

    def test_missing_or_changed_source_never_triggers_fallback(self):
        for path in (b"/nix/store/" + b"0" * 32 + b"-source\n", b"/tmp/substitute\n"):
            with self.subTest(path=path), patch.object(sp, "run") as process:
                process.return_value.stdout = path
                with self.assertRaises(ValueError):
                    LOCAL["generate"](["hello"])
                self.assertEqual(process.call_count, 1)
                self.assertEqual(process.call_args.args[0][:4],
                                 ("nix-store", "--store", "dummy://", "--print-fixed-path"))

    def test_validate_entire_selection_and_evaluator_settings(self):
        rev, src = "a" * 40, "/nix/store/" + "0" * 32 + "-source"
        package = "/nix/store/" + "1" * 32 + "-hello-2"
        rows = [[s, "hello", "2", package] for s in LOCAL["SYSTEMS"]]
        for wrong in (rows[:1], rows[::-1], rows * 2, rows[:1] + [["x86_64-linux", "other", "2", package]],
                      rows[:1] + [["x86_64-linux", "hello", "a" * 129, package]],
                      rows[:1] + [["x86_64-linux", "hello", "2", "/tmp/file"]], None):
            with self.subTest(wrong=wrong), patch.object(sp, "run") as process:
                with patch.dict(LOCAL["generate"].__globals__, {"pinned_source": lambda: (rev, src)}):
                    process.return_value.stdout = json.dumps(wrong).encode()
                    with self.assertRaises(ValueError):
                        LOCAL["generate"](["hello"])
                args = process.call_args.args[0]
                self.assertIn("--read-only", args)
                self.assertIn("--offline", args)
                self.assertIn("--restrict-eval", args)
                self.assertEqual(args[args.index("--store") + 1], "dummy://")
                self.assertEqual(args[args.index("allow-import-from-derivation") + 1], "false")
                self.assertEqual(args[args.index("allowed-uris") + 1], "")
                self.assertEqual(json.loads(args[args.index("namesJSON") + 1]), ["hello"])
        with patch.object(sp, "run") as process:
            process.return_value.stdout = b"a" * (LOCAL["MAX_BYTES"] + 1)
            with self.assertRaisesRegex(ValueError, "exceeds"):
                LOCAL["invoke"]("nix")

    @unittest.skipUnless(shutil.which("strace"), "strace unavailable")
    def test_no_network_daemon_or_store_mutation(self):
        # Trace our own evaluator only. No packages or build hooks run on this host.
        trace = self.work / "calls"
        prefix = ["strace", "-qq", "-f", "-s", "180", "-o", str(trace), "-e",
                  "trace=connect,sendto,open,openat,creat,mkdir,mkdirat,rename,renameat,renameat2,"
                  "unlink,unlinkat,symlink,symlinkat,link,linkat"]
        probe = sp.run([*prefix, sys.executable, "-c", "pass"], capture_output=True)
        if probe.returncode:
            self.skipTest("self-tracing unavailable")
        self.cli("hello", prefix=prefix)
        contents = trace.read_text()
        self.assertIn("/nix/store/", contents)
        for line in contents.splitlines():
            if re.search(r"\b(connect|sendto)\(", line):
                self.assertNotRegex(line, r"AF_INET|daemon-socket")
            if any(path in line for path in ("/nix/store/", "/nix/var/")):
                self.assertNotRegex(line, r"\b(O_WRONLY|O_RDWR|O_CREAT|O_TRUNC)\b")
                self.assertNotRegex(line, r"\b(creat|mkdir|rename|unlink|symlink|link)(at2?)?\(")


if __name__ == "__main__":
    unittest.main()
