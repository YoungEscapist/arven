#!/usr/bin/env python3
"""Check bounded I/O, no-clobber publication and offline Source Lab settings."""
from argparse import Namespace
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from boot import Serial  # noqa: F401  add the repository tools like the VM tests
import source_console as app


class SourceInputs(unittest.TestCase):
    def test_fragmented_shutdown_and_unrelated_output(self):
        for size in (1, 2, 8, 1024):
            reader = app.Decision()
            raw = b"long " + b"a" * 999 + b"NIXITH-CHOICE off\nNIXITH-CHOICE on\r\nNIXITH-SHUTDOWN\r\n"
            for pos in range(0, len(raw), size):
                reader.feed(raw[pos:pos + size])
                self.assertLessEqual(len(reader.rest), 129)
            self.assertEqual(reader.result(), "on")
        reader = app.Decision()
        reader.feed(b"source> off\nNIXITH-SHUTDOWN\n")
        self.assertIsNone(reader.result())

    def test_no_choice_on_ambiguous_or_interrupted_console(self):
        choice, stop = b"NIXITH-CHOICE off\n", b"NIXITH-SHUTDOWN\n"
        for raw in (b"", choice, choice + stop[:-1], stop + choice, choice + choice + stop,
                    choice + stop + stop, b"NIXITH-CHOICE ../../path\n" + stop,
                    b"NIXITH-CHOICE on \n" + stop, stop + choice[:-1]):
            reader = app.Decision()
            reader.feed(raw)
            with self.assertRaises(ValueError):
                reader.result()

    def test_destination_pinned_and_non_clobbering(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "dest"
            out.mkdir()
            moved = root / "moved"
            with app.personal.directory(out) as parent:
                out.rename(moved)
                out.mkdir()
                app.publish(parent, "choice", b"first")
                self.assertEqual((moved / "choice").read_bytes(), b"first")
                self.assertEqual((moved / "choice").stat().st_mode & 0o7777, 0o600)
                self.assertFalse(any(out.iterdir()))
                (moved / "link").symlink_to("choice")
                (moved / "missing").symlink_to("absent")
                for name in ("choice", "link", "missing", "../outside", "..", "."):
                    with self.assertRaises((ValueError, FileExistsError)):
                        app.publish(parent, name, b"second")
                self.assertEqual((moved / "choice").read_bytes(), b"first")
                self.assertFalse((root / "outside").exists())
                with patch.object(app.personal, "publish", side_effect=FileExistsError):
                    with self.assertRaises(FileExistsError):
                        app.publish(parent, "race", b"second")
                self.assertEqual(sorted(p.name for p in moved.iterdir()), ["choice", "link", "missing"])

    def test_load_only_exact_known_regular_project(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            key = (app.X86, "variant", "on")
            data = {key: b"expected"}
            config = Namespace(load=root / "input", system=None, example=None)
            config.load.write_bytes(b"expected")
            self.assertEqual(app.choose(config, data), key)
            for system, kind in [(app.arm.TARGET, None), (None, "component")]:
                with self.assertRaises(ValueError):
                    app.choose(Namespace(load=config.load, system=system, example=kind), data)
            for content in [b"", b"expected\n", b"x" * (app.MAX_CHOICE + 1)]:
                config.load.write_bytes(content)
                with self.assertRaises(ValueError):
                    app.choose(config, data)
            config.load.write_bytes(b"expected")
            for action in (os.link, os.symlink, None):
                path = root / "other"
                if action:
                    action(config.load, path)
                else:
                    os.mkfifo(path)
                with self.assertRaises(ValueError):
                    app.choose(Namespace(load=path, system=None, example=None), data)
                path.unlink()

    def test_offline_machine_only(self):
        for platform in app.SYSTEMS:
            cmd = app.command(platform, "kernel", "initrd", True, True, "on")
            self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
            self.assertEqual(cmd[cmd.index("-display") + 1], "none")
            self.assertEqual(cmd[cmd.index("-accel") + 1], "tcg")
            self.assertNotIn("-drive", cmd)
            self.assertIn("nixith.choice=on", cmd[cmd.index("-append") + 1].split())
            with self.assertRaises(ValueError):
                app.command(platform, "kernel", "initrd", True, True, "off unexpected=1")
        with patch.object(app.x86, "qemu", return_value=[
                "-append", "test", "-nic", "none", "-display", "none", "-serial", "chardev:tty",
                "-chardev", "stdio,id=tty,signal=off", "-device", "unexpected"]):
            with self.assertRaises(ValueError):
                app.command(app.X86, "kernel", "initrd", False, False, None)

    def test_lock_is_an_exact_constraint(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            good = root / "valid lock"
            good.write_bytes(b"known\n")
            app.require_lock(good, b"known\n")
            for bad in (b"", b"known", b"known\n\n", b"x" * (app.MAX_LOCK + 1)):
                path = root / "edited"
                path.write_bytes(bad)
                with self.assertRaises(ValueError):
                    app.require_lock(path, b"known\n")
            (root / "link").symlink_to(good)
            os.mkfifo(root / "fifo")
            for name in ("missing", "link", "fifo"):
                with self.assertRaises((OSError, ValueError)):
                    app.require_lock(root / name, b"known\n")

    def test_small_input_index(self):
        def sample(fault=None):
            blob = io.BytesIO()
            rows = {}
            with zipfile.ZipFile(blob, "w") as archive:
                for name in app.LIMITS:
                    data = name.encode("ascii")
                    if name.endswith(".nxsrc"):
                        platform = name.split("/")[0]
                        data = f"nixith-source-export-1\t{platform}\n".encode() + data
                    if name.endswith(".lock"):
                        system, kind, choice = name.split("/")
                        package, flag = (("xxd-render", "c_array") if kind == "variant"
                                         else ("xxd-include", "header"))
                        bit = int(choice == "on.lock")
                        data = (f"nit-build-lock-v1\trev\tcatalog\trecipe\t{system}\t{system}\t{package}\n"
                                f"flag\t{flag}\t{bit}\nbinary\thello\n").encode("ascii")
                        if fault == "opposite":
                            data = data.replace(b"\t0\n", b"\t1\n")
                        if fault == "target":
                            data = data.replace(b"x86_64-linux", b"aarch64-linux")
                    rows[name] = hashlib.sha256(data).hexdigest()
                    archive.writestr(name, data + (b"!" if name == fault else b""))
                if fault == "extra":
                    archive.writestr("extra", b"!")
                archive.writestr(app.INDEX, app.manifest(rows) + (b"\n" if fault == "schema" else b""))
            with zipfile.ZipFile(blob) as archive:
                return app.validate(archive)
        _, choices, locks = sample()
        self.assertEqual(len(choices), 8)
        self.assertEqual(choices.keys(), locks.keys())
        for fault in ("extra", "schema", "personal.py", "x86_64-linux/variant/on.nxsrc",
                      "aarch64-linux/component/on.lock", "opposite", "target"):
            with self.assertRaises(ValueError):
                sample(fault)


if __name__ == "__main__":
    unittest.main()
