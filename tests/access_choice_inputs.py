#!/usr/bin/env python3
"""Exercise the boundaries to and from the offline Nith selector, without a VM."""
import io
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import access_choice as choice  # noqa: E402
from nixith_newc import records  # noqa: E402


class Inputs(unittest.TestCase):
    def test_exactly_one_root_owned_file_and_no_following_payload(self):
        for size in (1, 2, 3, 4, 385, 4095, 8192):
            stream = io.BytesIO()
            stream.write(b"x" * 512)
            choice.append(stream, b"z" * size)
            data = stream.getvalue()
            self.assertEqual(len(data) % 512, 0)
            self.assertEqual(data[:512], b"x" * 512)
            self.assertEqual(data[534:558], b"0" * 23 + b"1")
            (name, mode, start, end), trailer = records(data, 512)
            self.assertEqual(name, b"project/entry.nith")
            self.assertEqual(mode, stat.S_IFREG | 0o444)
            self.assertEqual(data[start:end], b"z" * size)
            self.assertEqual(trailer, (None, 0, len(data), len(data)))
        for data in (b"", b"x" * 8193):
            with self.assertRaises(ValueError):
                choice.append(io.BytesIO(), data)
        stream = io.BytesIO()
        stream.write(b"x")
        with self.assertRaises(ValueError):
            choice.append(stream, b"x")

    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "one.nith"
            missing = Path(work) / "missing.nith"
            link = Path(work) / "link"
            link.symlink_to(path)
            fifo = Path(work) / "fifo"
            os.mkfifo(fifo)
            for data in (b"x", b"x" * 8192):
                path.write_bytes(data)
                self.assertEqual(choice.snapshot(path), data)
            for invalid in (missing, link, fifo, path.parent):
                with self.assertRaises(ValueError):
                    choice.snapshot(invalid)
            for data in (b"", b"\0", b"prefix\0suffix", b"x" * 8193):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    choice.snapshot(path)

    def test_changing_file_and_partial_read(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "one"
            path.write_bytes(b"first")
            meta = path.stat()
            changed = Path(work) / "two"
            changed.write_bytes(b"other")
            changed.replace(path)
            with patch.object(os, "lstat", return_value=meta), self.assertRaisesRegex(ValueError, "changed"):
                choice.snapshot(path)
            with patch.object(os, "read", return_value=b"oth"), self.assertRaisesRegex(ValueError, "changed"):
                choice.snapshot(path)

    def test_single_successful_verdict_only(self):
        def result(*lines, exit_code=0):
            return sp.CompletedProcess([], exit_code, b"\r\n".join(lines) + b"\r\n")

        begin, end = choice.CONTEXT, b"NIXITH-SHUTDOWN"
        yes, other = (b"NX-SELECT accepted " + p.encode() for p in choice.NAMES)
        no = b"NX-SELECT rejected"
        for name, message in zip(choice.NAMES, (yes, other), strict=True):
            self.assertEqual(choice.selection(result(b"Linux", begin, message, end)), name)
        with self.assertRaisesRegex(ValueError, "Nith project rejected"):
            choice.selection(result(begin, no, end))
        for failure in (result(), result(yes, end), result(begin, yes), result(begin, yes, end, exit_code=1),
                        result(begin, yes, other, end), result(begin, yes, no, end), result(begin, end, yes),
                        result(begin, yes + b" secret", end), result(begin, yes, end, end)):
            with self.assertRaisesRegex(ValueError, "^incomplete Access Lab selection VM$"):
                choice.selection(failure)

    def test_no_interactive_input_storage_or_network(self):
        safe = choice.vm.qemu("kernel", "initrd", software=True)
        cmd = choice.command("kernel", "initrd", True)
        self.assertIn("nixith.select-test=1", cmd[cmd.index("-append") + 1].split())
        self.assertIn("type=1,product=NixithAccessSelect1", cmd)
        self.assertNotIn("nixith.access-test=1", " ".join(map(str, cmd)))
        for flag in ("-drive", "-monitor", "-chardev", "-virtfs", "-device", "-netdev", "-nic", "-serial"):
            with patch.object(choice.vm, "qemu", return_value=safe + [flag, "test"]):
                with self.subTest(flag=flag), self.assertRaises(ValueError):
                    choice.command("kernel", "initrd", True)
        for flag, value in (("-nic", "user"), ("-display", "gtk"), ("-serial", "telnet")):
            bad = safe.copy()
            bad[bad.index(flag) + 1] = value
            with patch.object(choice.vm, "qemu", return_value=bad), self.assertRaises(ValueError):
                choice.command("kernel", "initrd", True)


if __name__ == "__main__":
    unittest.main()
