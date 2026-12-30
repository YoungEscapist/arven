#!/usr/bin/env python3
"""Exercise build-lock argument validation, snapshots and no-clobber publication."""
from argparse import ArgumentParser, Namespace
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import source_build_lock as app
import personal


class SourceBuildLockInputs(unittest.TestCase):
    def parser(self):
        parser = ArgumentParser(allow_abbrev=False)
        app.options(parser)
        parser.add_argument("--plan", action="store_true")
        parser.add_argument("--activate", action="store_true")
        parser.add_argument("--both", action="store_true")
        return parser

    def args(self, **values):
        defaults = dict(save_build_lock=None, require_build_lock=None, plan=True,
                        activate=False, both=False)
        defaults.update(values)
        return Namespace(**defaults)

    def bind(self, root, args, select):
        root.mkdir(parents=True, exist_ok=True)
        work, meta, inputs = (root / name for name in ("work", "meta", "inputs"))
        for directory in (work, meta, inputs):
            directory.mkdir()
        return app.bind(work, args, select, meta, inputs, "request"), work

    def test_once_and_validate(self):
        parser = self.parser()
        self.enterContext(redirect_stderr(io.StringIO()))
        with self.assertRaises(SystemExit):
            parser.parse_args(["--save-build-lock", "a.lock", "--save-build-lock", "b.lock"])
        with self.assertRaises(SystemExit):
            parser.parse_args(["--require-build-lock", "a.lock", "--require-build-lock", "b.lock"])

        with self.assertRaises(SystemExit):
            parser.parse_args(["--require-build-lock", "a.lock", "--save-build-lock", "b.lock"])
        for args in (self.args(plan=False, save_build_lock=Path("a.lock")),
                     self.args(activate=True, save_build_lock=Path("a.lock")),
                     self.args(both=True, require_build_lock=Path("a.lock"))):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                app.validate(parser, args)
        app.validate(parser, self.args())
        app.validate(parser, self.args(require_build_lock=Path("a.lock")))

    def test_destination_requires_new_lock_suffix(self):
        # A TMPDIR under /dev/shm would mask the specific refusal being tested.
        with tempfile.TemporaryDirectory(dir='/tmp') as folder:
            root = Path(folder)
            for name in ("pin.txt", "pin.lock"):
                destination = root / name
                if name.endswith(".txt"):
                    with self.assertRaisesRegex(ValueError, "new .lock"):
                        self.bind(root / "bad-suffix", self.args(save_build_lock=destination),
                                  lambda *unused: b"bytes")
                else:
                    destination.write_bytes(b"existing")
                    with self.assertRaisesRegex(ValueError, "new .lock"):
                        self.bind(root / "existing", self.args(save_build_lock=destination),
                                  lambda *unused: b"bytes")
                    self.assertEqual(destination.read_bytes(), b"existing")

    def test_publish_is_atomic_and_never_replaces_a_racer_or_link(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "pin.lock"
            source = root / "snapshot"
            source.write_bytes(b"signed plan bytes")
            pin = app.Pin(source, target)
            with redirect_stdout(io.StringIO()):
                pin.publish()
            self.assertEqual(target.read_bytes(), b"signed plan bytes")
            self.assertEqual(target.stat().st_mode & 0o777, 0o400)
            with self.assertRaises(FileExistsError):
                pin.publish()
            self.assertEqual(target.read_bytes(), b"signed plan bytes")

            linked = root / "linked.lock"
            linked.symlink_to(target.name)
            with self.assertRaises(FileExistsError):
                app.Pin(source, linked).publish()
            self.assertTrue(linked.is_symlink())
            self.assertEqual(target.read_bytes(), b"signed plan bytes")

            raced = root / "raced.lock"
            original_publish = personal.publish

            def create_competitor(stage, output):
                output.write_bytes(b"competitor")
                return original_publish(stage, output)

            with patch.object(personal, "publish", side_effect=create_competitor):
                with self.assertRaises(FileExistsError):
                    app.Pin(source, raced).publish()
            self.assertEqual(raced.read_bytes(), b"competitor")
            self.assertFalse(list(root.glob(".nit-lock-*")))

    def test_required_input_is_read_through_personal_and_pinned(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "input.lock"
            source.write_bytes(b"authenticated lock bytes")
            calls = []

            def select(*args):
                calls.append(args)
                return b"selected lock bytes"

            (selected, pin), work = self.bind(
                root / "valid", self.args(require_build_lock=source), select)
            self.assertEqual(selected, b"selected lock bytes")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][4:], ("--print-lock", *pin.args))
            self.assertEqual(pin.path.read_bytes(), b"authenticated lock bytes")

            replacement = root / "replacement"
            replacement.write_bytes(b"different bytes")
            replacement.replace(source)
            self.assertEqual(pin.path.read_bytes(), b"authenticated lock bytes")
            self.assertEqual(pin.args[0], "--require-build-lock")
            self.assertEqual(work.joinpath("selection.build.lock").read_bytes(),
                             b"authenticated lock bytes")

            for name, setup in (
                    ("symlink.lock", lambda path: path.symlink_to(source)),
                    ("fifo.lock", lambda path: os.mkfifo(path))):
                bad = root / name
                setup(bad)
                with self.subTest(name=name), self.assertRaises((OSError, ValueError)):
                    self.bind(root / name.replace(".", "-"),
                              self.args(require_build_lock=bad), select)

    def test_new_selection_snapshots_first_bytes_before_second_select(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as folder:
            root = Path(folder)
            destination = root / "new.lock"
            seen = []

            def select(*args):
                seen.append(args)
                return b"first signed selection" if "--print-build-lock" in args else b"verified plan"

            (selected, pin), _ = self.bind(
                root / "work", self.args(save_build_lock=destination), select)
            self.assertEqual(selected, b"verified plan")
            self.assertEqual([call[4] for call in seen], ["--print-build-lock", "--print-lock"])
            self.assertEqual(pin.path.read_bytes(), b"first signed selection")
            self.assertEqual(seen[1][4:], ("--print-lock", *pin.args))

    def test_empty_and_oversized_input_rejected_before_select(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for size in (0, app.LIMIT + 1):
                source = root / f"{size}.lock"
                source.write_bytes(b"x" * size)
                with self.subTest(size=size), self.assertRaises(ValueError):
                    self.bind(root / str(size), self.args(require_build_lock=source),
                              lambda *unused: self.fail("unexpected selection"))

    def test_select_failures_propagate(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def fail_first(*args):
                raise RuntimeError("selection unavailable")

            with self.assertRaisesRegex(RuntimeError, "selection unavailable"):
                self.bind(root / "first", self.args(), fail_first)

            calls = []

            def fail_second(*args):
                calls.append(args)
                if "--print-lock" in args:
                    raise RuntimeError("verification unavailable")
                return b"selected lock bytes"

            with self.assertRaisesRegex(RuntimeError, "verification unavailable"):
                self.bind(root / "second", self.args(), fail_second)
            self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
