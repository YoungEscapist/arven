#!/usr/bin/env python3
"""Check Source Lab chooser rendering and input without a terminal or QEMU."""
from contextlib import nullcontext
import os
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import source_choose as ui


PLATFORM = "x86_64-linux"
CHOICES = (
    ("variant", "off", 2, (("xxd-render.nar", False),)),
    ("variant", "on", 2, (("xxd-include.nar", True), ("xxd-render-c.nar", False))),
    ("component", "off", 0, (("xxd-include.nar", True),)),
    ("component", "on", 4, (("xxd-include.nar", False), ("xxd-header.nar", False))),
)


class SourceChooseView(unittest.TestCase):
    def test_full_list_and_cached_confirmation(self):
        menu = ui.Menu(selected=1)
        frame = ui.render(PLATFORM, CHOICES, menu, (80, 24))
        for expected in ("NixithOS Next · Source Lab r7", "Choose a project", PLATFORM,
                         "Build VMs", "> 2  C array", "show → C array", "c_array = true",
                         "hello 2.12.3 · Nixpkgs", "Build       xxd-render-c.nar",
                         "Reuse       xxd-include.nar", ".nith project only · no VMs start"):
            self.assertIn(expected, frame)
        self.assertNotIn("\x1b", frame)
        self.assertIn("\x1b[1;36m", ui.render(PLATFORM, CHOICES, menu, (80, 24), color=True))
        menu.confirm = True
        frame = ui.render(PLATFORM, CHOICES, menu, (80, 24))
        self.assertIn("Save project?", frame)
        self.assertIn("> 2  C array", frame)
        self.assertNotIn("Hexadecimal", frame)
        self.assertIn("Enter · save", frame)

    def test_compact_russian_and_dimensions(self):
        menu = ui.Menu(selected=2, lang=1)
        frame = ui.render("aarch64-linux", CHOICES, menu, (48, 12))
        for expected in ("Выбор проекта", "aarch64-linux", "> 3  Утилита xxd",
                         "0 сбор. ВМ", "header = false", "Добавляет xxd --include",
                         "hello 2.12.3 · Nixpkgs", "Повторно · xxd-include", "L EN"):
            self.assertIn(expected, frame)
        self.assertNotIn("─", frame)
        for width, height in ((5, 2), (33, 9), (34, 10), (40, 12), (64, 16), (80, 24)):
            for menu.lang in (0, 1):
                for menu.confirm in (False, True):
                    for menu.selected in range(4):
                        frame = ui.render(PLATFORM, CHOICES, menu, (width, height), color=True)
                        plain = re.sub(r"\x1b\[[0-9;]*m", "", frame).split("\r\n")
                        with self.subTest(width=width, height=height, menu=menu):
                            self.assertLessEqual(len(plain), height)
                            self.assertTrue(all(len(line) < width for line in plain))

    def test_locale_order_and_plan_validation(self):
        with patch.dict(os.environ, {"LANG": "ru_RU.UTF-8"}, clear=True):
            self.assertEqual(ui.language(), 1)
        with patch.dict(os.environ, {"LC_MESSAGES": "ru_RU.UTF-8", "LANG": "C"}, clear=True):
            self.assertEqual(ui.language(), 1)
        with patch.dict(os.environ, {"LC_ALL": "C.UTF-8", "LC_MESSAGES": "ru"}, clear=True):
            self.assertEqual(ui.language(), 0)
        ui.check_choices(PLATFORM, CHOICES)
        with self.assertRaisesRegex(ValueError, "project list"):
            ui.check_choices("aarch64-linux\x1b[A", CHOICES)
        invalid = ("component", "on", 4, (("xxd-include.nar", False), ("secret/path", False)))
        with self.assertRaisesRegex(ValueError, "^unexpected Source Lab build plan$"):
            ui.check_choices(PLATFORM, (*CHOICES[:3], invalid))

    def test_navigation_and_confirm_state(self):
        menu = ui.Menu()
        menu.key("k")
        self.assertEqual(menu.selected, 3)
        menu.key("j")
        self.assertEqual(menu.selected, 0)
        menu.key("2")
        menu.key("L")
        self.assertEqual((menu.selected, menu.lang), (1, 1))
        self.assertIsNone(menu.key("enter", visible=False))
        self.assertFalse(menu.confirm)
        self.assertIsNone(menu.key("enter"))
        self.assertTrue(menu.confirm)
        menu.key("4")
        self.assertEqual(menu.selected, 1)
        self.assertIsNone(menu.key("enter"))
        self.assertEqual(menu.key("enter", save=True), "save")
        self.assertEqual(menu.key("q"), "cancel")
        self.assertIsNone(menu.key("esc"))
        self.assertFalse(menu.confirm)
        self.assertEqual(menu.key("esc"), "cancel")

    def test_split_sequences_and_control_payloads(self):
        decoder = ui.Keys()
        for data, expected in (
                (b"\x1b", []), (b"[", []), (b"B\x1bOA", ["j", "k"]),
                (b"\x1b[200", []), (b"~2\r\nq\x1b[", []), (b"201~", []),
                (b"\x1b]title\r", []), (b"\x1b\\L", ["L"]),
                (b"\x1b[1;\r", []), (b"5u", []),
                (b"\x1b(4", []), (b"\x1b\r", []),
                (b"\xc2\x9b3", ["3"]), (b"\x9bA", ["k"]),
                (b"\x03\x04", ["q", "q"]), (b"\x1b", [])):
            with self.subTest(data=data):
                self.assertEqual(decoder.feed(data), expected)
        self.assertEqual(decoder.expire(), "esc")
        self.assertIsNone(decoder.expire())

    def run_input(self, *inputs):
        frames = []
        chunks = iter(inputs)
        now = 0

        def readable(readers, writers, errors, timeout):
            nonlocal current, now
            current = next(chunks)
            if current is None:
                now += timeout
                return [], [], []
            return readers, [], []

        current = None
        with (patch.object(ui, "terminal", nullcontext),
              patch.object(ui, "ready", readable),
              patch.object(ui, "output", frames.append),
              patch.object(ui.os, "read", side_effect=lambda *_: current),
              patch.object(ui.os, "get_terminal_size", return_value=os.terminal_size((80, 24))),
              patch.object(ui.time, "monotonic", side_effect=lambda: now),
              patch.dict(os.environ, {"NO_COLOR": "", "LANG": "C"}, clear=True)):
            return ui.select(PLATFORM, CHOICES), b"".join(frames)

    def test_separate_enter_after_visible_confirmation(self):
        pair, frames = self.run_input(b"2\r\r", b"\r", None, b"\r")
        self.assertEqual(pair, ("variant", "on"))
        self.assertIn(b"\x1b[H", frames)
        self.assertIn(b"\x1b[J", frames)
        self.assertIn(b"Save project?", frames)
        self.assertNotRegex(frames, br"\x1b\[[0-9;]*m")

    def test_abort_even_in_a_truncated_escape_sequence(self):
        for sequence in (b"\x1b[200~", b"\x1b]", b"\x1b[", b"\x1b"):
            for cancel in (b"\x03", b"\x04"):
                with self.subTest(sequence=sequence, cancel=cancel):
                    pair, frames = self.run_input(b"2\r", None, sequence, cancel)
                    self.assertIsNone(pair)
                    self.assertIn(b"Save project?", frames)

    def test_paste_and_unknown_controls_cannot_save(self):
        pair, frames = self.run_input(
            b"2\r", None, b"\x1b[200~4\r", b"\r\x1b[201~",
            b"\x1b[13u\r", b"\r\n", b"\x1b]", b"\r", b"\x07", b"\x04",
        )
        self.assertIsNone(pair)
        self.assertIn(b"Save project?", frames)
        self.assertNotIn(b"> 4", frames)


if __name__ == "__main__":
    unittest.main()
