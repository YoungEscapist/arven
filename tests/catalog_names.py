#!/usr/bin/env python3
"""Exercise the names-only catalogue without evaluating or downloading Nixpkgs."""
import json
from pathlib import Path
import runpy
import subprocess as sp
import sys
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "catalog/names.py"
MODULE = runpy.run_path(str(SCRIPT))
generate = MODULE["generate"]
local = MODULE["local"]
REV = "a" * 40
SOURCE = "/nix/store/" + "0" * 32 + "-source"


class CatalogueNames(unittest.TestCase):
    def generate_for(self, arm, x86):
        replies = [json.dumps(names).encode() for names in (arm, x86)]
        with patch.object(local, "pinned_source", return_value=(REV, SOURCE)) as pin, \
                patch.object(local, "invoke", side_effect=replies) as invoke:
            data = generate()
            pin.assert_called_once_with()
            self.assertEqual(invoke.call_count, 2)
            for call, system in zip(invoke.call_args_list, local.SYSTEMS, strict=True):
                expression = str(SCRIPT.with_suffix(".nix"))
                self.assertEqual(call.args, (
                    "nix", "--extra-experimental-features", "nix-command", "--store", "dummy://",
                    "--offline", "eval", "--read-only", "--restrict-eval", "--option", "allowed-uris", "",
                    "--option", "allow-import-from-derivation", "false", "-I", SOURCE, "-I", expression,
                    "--json", "--file", expression, "--argstr", "source", SOURCE,
                    "--argstr", "system", system, "names"))
            return data

    def test_merge_filter_and_byte_order(self):
        invalid = ["", "_private", "-flag", "a.b", "a\tb", "a\nb", "пакет", "a" * 129]
        arm = ["lib", "busybox", "z_arm", "z_arm", "A-1", *invalid]
        x86 = ["lib", "busybox", "9-x86", "a" * 128]
        expected = (f"nit-names-v1\t{REV}\t6\n"
                    "9-x86\tx86_64-linux\nA-1\taarch64-linux\n"
                    f"{'a' * 128}\tx86_64-linux\nbusybox\tboth\nlib\tboth\nz_arm\taarch64-linux\n")
        self.assertEqual(self.generate_for(arm, x86), expected.encode("ascii"))
        self.assertEqual(self.generate_for(arm[::-1], x86[::-1]), expected.encode("ascii"))

    def test_reject_incomplete_or_malformed_evaluation(self):
        for invalid in ([], ["_hidden"], ["ok", 1], None, {}, "busybox"):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.generate_for(["busybox"], invalid)
        with patch.object(local, "pinned_source", side_effect=ValueError("not local")), \
                patch.object(local, "invoke") as invoke:
            with self.assertRaisesRegex(ValueError, "not local"):
                generate()
            invoke.assert_not_called()

    def test_union_limits(self):
        names = [f"n{i}" for i in range(65536)]
        data = self.generate_for(names, ["n1"])
        self.assertTrue(data.startswith(f"nit-names-v1\t{REV}\t65536\n".encode()))
        with self.assertRaisesRegex(ValueError, "65536"):
            self.generate_for(names, ["extra"])
        # Both individual replies fit the 1 MiB evaluator limit.
        with self.assertRaisesRegex(ValueError, "2 MiB"):
            self.generate_for([f"a{i:0127}" for i in range(7600)], [f"x{i:0127}" for i in range(7600)])

    def test_no_arguments_or_user_supplied_source(self):
        result = sp.run([sys.executable, SCRIPT, "--source", "/tmp"], capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"usage:", result.stderr)


if __name__ == "__main__":
    unittest.main()
