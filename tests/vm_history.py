#!/usr/bin/env python3
"""Exercise the state protocol without compiling a generation or starting QEMU."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import vm_store as store  # noqa: E402


class History(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "state"
        self.index = self.state / "state.json"

    def initialize(self):
        with store.transaction(self.state) as (state, history):
            for digest in ("a", "b"):
                history["entries"].append({"source": "/tmp/тест vm/system.nith", "digest": digest * 64})
            store.select(state, history, 1)
        return store.load(self.state)

    def test_failed_first_switch_creates_nothing(self):
        self.assertEqual(store.load(self.state), store.empty())
        with self.assertRaisesRegex(RuntimeError, "halted"):
            with store.transaction(self.state) as (directory, _):
                (directory / "candidate").touch()
                raise RuntimeError("halted")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_refuse_unrelated_directories_and_symlinks(self):
        linked = self.root / "link"
        linked.symlink_to(self.state)
        self.state.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "unrecognised"):
            store.load(self.state)
        with self.assertRaisesRegex(ValueError, "private"):
            store.load(linked)
        self.index.symlink_to(self.root / "missing")
        with self.assertRaisesRegex(ValueError, "regular"):
            store.load(self.state)
        self.assertFalse((self.root / "missing").exists())

    def test_private_modes(self):
        self.initialize()
        self.index.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "private"):
            store.load(self.state)
        self.index.chmod(0o600)
        self.state.chmod(0o750)
        with self.assertRaisesRegex(ValueError, "private"):
            store.load(self.state)

    def test_visibility_while_switching(self):
        earlier = self.initialize()
        with store.transaction(self.state) as (path, history):
            with self.assertRaisesRegex(ValueError, "another process"):
                with store.transaction(self.state):
                    self.fail("writer was not excluded")
            self.assertEqual(store.load(self.state), earlier)
            store.select(path, history, 2)
        selected = store.load(self.state)
        self.assertEqual((selected["selected"], selected["previous"]), (2, 1))
        previous = self.index.stat().st_ino
        store.select(self.state, selected, 2)
        self.assertEqual(previous, self.index.stat().st_ino)

    def test_first_publication_detects_race(self):
        with self.assertRaises(FileExistsError):
            with store.transaction(self.state) as (directory, history):
                history["entries"].append({"source": "/entry", "digest": "1" * 64})
                store.select(directory, history, 1)
                self.state.mkdir(mode=0o700)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_interruption_before_replace_preserves_previous(self):
        self.initialize()
        before = self.index.read_bytes()
        for how in ("fsync", "replace"):
            with self.subTest(failure=how), self.assertRaises(OSError):
                with store.transaction(self.state) as (path, history):
                    with patch.object(os, how, side_effect=OSError("interrupted")):
                        store.select(path, history, 2)
            self.assertEqual(self.index.read_bytes(), before)
            self.assertEqual(set(self.state.iterdir()), {self.index})

    def test_checksum_and_malformed_history(self):
        self.initialize()
        body = json.loads(self.index.read_bytes())
        self.index.write_text(json.dumps({**body, "selected": 2}))
        with self.assertRaisesRegex(ValueError, "checksum"):
            store.load(self.state)
        for key, value in (("selected", True), ("selected", -1), ("selected", 3), ("selected", None),
                           ("previous", 1), ("previous", "1"), ("format", 1), ("entries", [])):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self.index.write_text(json.dumps({**body, key: value}))
                store.load(self.state)
        self.index.write_bytes(b" " * (store.LIMIT + 1))
        with self.assertRaisesRegex(ValueError, "regular"):
            store.load(self.state)

    def test_invalid_names_cannot_escape_state(self):
        valid = self.initialize()
        for key, value in (("source", "relative"), ("source", "/prefix\ncommand"), ("source", None),
                           ("digest", "../../etc"), ("digest", "a" * 63), ("digest", None)):
            history = store.load(self.state)
            history["entries"][0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                store.commit(self.state, history)
            self.assertEqual(store.load(self.state), valid)


if __name__ == "__main__":
    unittest.main()
