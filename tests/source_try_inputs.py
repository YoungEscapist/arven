#!/usr/bin/env python3
"""Check the source selection, build publication and activation protocol without booting."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest
from unittest.mock import patch

from boot import Serial  # noqa: F401  add the repository tools like the VM tests
import source_console as app
import source_try as trial


class TrialInputs(unittest.TestCase):
    def test_select_known_verdict_after_clean_shutdown(self):
        def answer(*lines, status=0):
            return sp.CompletedProcess([], status, b"\r\n".join(lines) + b"\r\n")

        start = trial.CONTEXT
        end = b"NIXITH-SHUTDOWN"
        for system in app.SYSTEMS:
            for kind, choice in trial.NAMES:
                msg = f"NX-OPTIONS accepted {system} {kind} {choice}".encode("ascii")
                self.assertEqual(trial.verdict(answer(start, msg, end)), (system, kind, choice))
                for bad in (answer(start, msg), answer(msg, end), answer(start, msg, end, status=1),
                            answer(start, msg, msg, end), answer(start, msg + b" unexpected", end),
                            answer(start, b"NX-OPTIONS rejected", msg, end), answer(start, end, msg)):
                    with self.assertRaisesRegex(ValueError, "incomplete"):
                        trial.verdict(bad)
        with self.assertRaisesRegex(ValueError, "unsupported Nith"):
            trial.verdict(answer(start, b"NX-OPTIONS rejected", end))

    def test_activation_precedes_prompt_and_clean_shutdown(self):
        active = b"  Source Kit  /  verified NARs  /  active in RAM\r\n"
        ready, end = b"NIXITH-SOURCE ready\r\n", b"NIXITH-SHUTDOWN\r\n"
        for fragment in (1, 7, 16384):
            choice = app.Decision(trial=True)
            data = active + ready + b"NIXITH-CHOICE off\r\n" + end
            for index in range(0, len(data), fragment):
                choice.feed(data[index:index + fragment])
            self.assertEqual(choice.result(), "off")
        for bad in (end, ready + end, active + end, ready + active + end, active + active + ready + end,
                    active + ready, end + active + ready, b"NIXITH-SOURCE activation failed\n" + end):
            choice = app.Decision(trial=True)
            choice.feed(bad)
            with self.assertRaises(ValueError):
                choice.result()

    def test_separate_compiler_and_target(self):
        with patch.object(app.os, "uname") as platform, patch.object(trial.shutil, "which") as which:
            platform.return_value.machine = "x86_64"
            with patch.dict(os.environ, {"QEMU": "x86", "QEMU_AARCH64": "arm"}):
                which.side_effect = lambda name: name == "arm"
                self.assertEqual(trial.compiler(), app.arm.TARGET)
                which.side_effect = lambda name: name in ("x86", "arm")
                self.assertEqual(trial.compiler(), app.X86)
                platform.return_value.machine = "aarch64"
                self.assertEqual(trial.compiler(), app.arm.TARGET)
                which.side_effect = lambda name: False
                with self.assertRaises(ValueError):
                    trial.compiler()

    def test_activation_requires_imported_results(self):
        for system in app.SYSTEMS:
            for flag in app.SELECTIONS:
                args = (system, "kernel", "initrd", True, False, flag)
                with self.assertRaises(ValueError):
                    app.command(*args, activate=True)
                for activate in (True, False):
                    args_list = app.command(*args, imported=True, activate=activate)
                    options = args_list[args_list.index("-append") + 1].split()
                    self.assertIn("nixith.source-results=1", options)
                    self.assertEqual("nixith.source-try=1" in options, activate)
                    self.assertNotIn("-drive", args_list)
                    self.assertEqual(args_list[args_list.index("-nic") + 1], "none")

    def test_concurrent_creator_and_renamed_parent(self):
        with tempfile.TemporaryDirectory() as work, ExitStack() as stack:
            root = Path(work)
            first = root / "host"
            first.mkdir()
            where = trial.Destination.open(stack, first / "published")
            (first / "published").mkdir()
            with self.assertRaises(FileExistsError):
                where.publish({"build.lock": b"data"})
            self.assertEqual(list((first / "published").iterdir()), [])
            self.assertEqual(list(first.iterdir()), [first / "published"])
            moved = trial.Destination.open(stack, first / "other")
            first.rename(root / "old")
            first.mkdir()
            with self.assertRaisesRegex(ValueError, "parent changed"):
                moved.publish({"build.lock": b"data"})
            self.assertFalse(any(first.iterdir()))
            self.assertFalse((root / "old/other").exists())

    def test_no_partial_output(self):
        with tempfile.TemporaryDirectory() as work, ExitStack() as stack:
            folder = Path(work)
            target = trial.Destination.open(stack, folder / "result")
            with patch.object(trial, "publish_files", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    target.publish({"build.lock": b"data"})
            self.assertEqual(list(folder.iterdir()), [])
            target.publish({"build.lock": b"data"})
            self.assertEqual((folder / "result/build.lock").read_bytes(), b"data")
            with self.assertRaises(ValueError):
                trial.Destination.open(stack, folder / "result")


if __name__ == "__main__":
    unittest.main()
