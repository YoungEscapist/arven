#!/usr/bin/env python3
"""Verify the bounded, two-frame transfer used between offline VM sessions."""
from argparse import Namespace
from pathlib import Path
import tempfile
import unittest

import vm_source_transfer as transfer

PAIR = {"first": b"one", "second": b"two"}
ONE = b"NIT-XFER first 6f6e65"
TWO = b"NIT-XFER second 74776f"


class Frames(unittest.TestCase):
    def test_missing_nars_identify_each_build_step_once(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            args = Namespace(system="aarch64-linux", package=output / "base",
                             component=output / "component", outputs=output)
            with self.assertRaises(ValueError) as error:
                transfer.preflight(args)
            for target in ("package", "component-package", "variant-pair"):
                self.assertEqual(str(error.exception).count("make arm64-source-" + target), 1)
            self.assertFalse(any(output.iterdir()))

    def test_exact_bytes_and_no_metadata(self):
        message = b"boot\r\n" + ONE + b"\r\nanother unrelated line\n" + TWO + b"\r\n"
        self.assertEqual(transfer.collect(message, PAIR), PAIR)

    def test_order_and_encoding(self):
        for row in (b"", ONE + b" ", ONE + b"0", ONE + b"00", ONE[:-1], ONE.upper(),
                    b"NIT-XFER first ../x", b"NIT-XFER second 6f6e65", b"NIT-XFER first 6f6E65",
                    b"NIT-XFER first " + b"00" * (transfer.MAX + 1), b"NIT-XFER first \xff"):
            with self.assertRaises(ValueError):
                transfer.collect(row + b"\n" + TWO, PAIR)
        for items in [(TWO, ONE), (ONE, ONE), (ONE, TWO, TWO), (TWO,), (ONE,)]:
            with self.assertRaises(ValueError):
                transfer.collect(b"\n".join(items), PAIR)

    def test_expected_local_inputs_and_distinct_choices(self):
        with self.assertRaises(ValueError):
            transfer.collect(ONE + b"\n" + TWO, {**PAIR, "second": b"another"})
        with self.assertRaises(ValueError):
            transfer.collect(ONE + b"\nNIT-XFER second 6f6e65", dict.fromkeys(PAIR, b"one"))


if __name__ == "__main__":
    unittest.main()
