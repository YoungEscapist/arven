#!/usr/bin/env python3
"""Check Brush selection, offline artifacts and old VM routing without any VM."""
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_install
import console_saved as saved
import make_workstation
import workstation_brush as brush
import workstation_default as default


class StagedInputs(unittest.TestCase):
    """The ISO build needs the five real, pinned files from the Brush store."""

    def test_artifacts(self):
        for name, path in brush.artifacts().items():
            self.assertEqual(len(brush.verified(name, path)), brush.INPUTS[name][1])


class Inputs(unittest.TestCase):
    """Source-only checks must run on a host with no staged image inputs."""
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "build")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def test_artifact_layout(self):
        inputs = brush.artifacts()
        self.assertEqual(set(inputs), {"brush", "libm.so.6", "libc.so.6",
                                       "libgcc_s.so.1", "ld-linux-x86-64.so.2"})
        with patch.dict(os.environ, NIXITH_BRUSH_STORE=str(self.work)):
            self.assertTrue(all(path.is_relative_to(self.work) for path in brush.artifacts().values()))
            with self.assertRaisesRegex(ValueError, "make brush-inputs"):
                brush.verified("brush", brush.artifacts()["brush"])

    def test_corrupt_inputs(self):
        item = "libgcc_s.so.1"
        path = self.work / "copy"
        path.write_bytes(bytes(brush.INPUTS[item][1]))
        with self.assertRaisesRegex(ValueError, "digest"):
            brush.verified(item, path)
        path.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "invalid"):
            brush.verified(item, path)
        path.unlink()
        os.mkfifo(path)
        with self.assertRaisesRegex(ValueError, "invalid"):
            brush.verified(item, path)
        path.unlink()
        path.symlink_to(brush.artifacts()[item])
        with self.assertRaises(OSError):
            brush.verified(item, path)

    def test_template_cardinality(self):
        path = self.work / "console"
        for source in ("blank\n", "a\na\n"):
            path.write_text(source)
            with self.assertRaisesRegex(ValueError, "unexpected shell setting"):
                brush.replace(path, "a\n", "b\n")
            self.assertEqual(path.read_text(), source)

    def test_default_and_explicit(self):
        for arguments, expected in (([], "brush"), (["--shell", "busybox"], "busybox"),
                                    (["--shell", "brush"], "brush")):
            with patch.object(sys, "argv", ["make_workstation.py", str(self.work / "kit"), *arguments]), \
                    patch.object(make_workstation.sp, "run") as run, patch.object(make_workstation.iso, "publish"):
                make_workstation.main()
            cmd = run.call_args.args[0]
            self.assertIn("--workstation", cmd)
            self.assertEqual(cmd.count("--shell"), 1)
            self.assertEqual(cmd[cmd.index("--shell") + 1], expected)
            self.assertNotIn("--client", cmd)

    def test_nith_shell_reaches_the_builder_without_an_implicit_override(self):
        for extra in ([], ["--shell", "busybox"], ["--shell", "brush"]):
            flags = ["--system-profile", "custom.nith", *extra]
            with patch.object(sys, "argv", ["make_workstation.py", str(self.work / "kit"), *flags]), \
                    patch.object(make_workstation.sp, "run") as run, patch.object(make_workstation.iso, "publish"):
                make_workstation.main()
            cmd = run.call_args.args[0]
            self.assertEqual(cmd.count("--shell"), int(bool(extra)))
            if extra:
                self.assertEqual(cmd[cmd.index("--shell") + 1], extra[1])
            self.assertEqual(str(cmd[cmd.index("--system-profile") + 1]), "custom.nith")

    def test_reject_ambiguous_or_mixed_inputs(self):
        for function, flags in (
            (make_workstation.main, ["--shell", "ash"]),
            (make_workstation.main, ["--shell", "brush", "--shell", "busybox"]),
            (console_install.main, ["--shell", "brush"]),
            (console_install.main, ["--workstation", "--shell", "brush", "--client", "custom"]),
            (console_install.main, ["--workstation", "--shell", "brush", "--setup", "custom"]),
        ):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()), \
                    patch.object(sys, "argv", ["builder", str(self.work / "kit"), *flags]), \
                    patch.object(make_workstation.sp, "run") as run, self.assertRaises(SystemExit) as failure:
                function()
            self.assertEqual(failure.exception.code, 2)
            run.assert_not_called()
            self.assertFalse((self.work / "kit").exists())

    def test_paired_brush_is_explicit_and_needs_the_matched_profile(self):
        def login(*args):
            self.fail("unexpected installed login")

        class ReachedBase(Exception):
            pass

        paired = {"paired_brush_setup": login}
        legacy = {"installed_setup": login}
        common = ["--workstation", "--system-profile", "fixture.nith"]
        for callbacks, declared, flags, accepted in (
            (paired, "brush", ["--access-audit"], True),
            (legacy, "busybox", ["--access-audit"], True),
            (legacy, "brush", ["--access-audit"], False),
            (paired, "busybox", ["--access-audit"], False),
            (paired, "brush", [], False),
            (paired, None, ["--access-audit", "--shell", "brush"], False),
            (paired, "brush", ["--access-audit", "--setup", "alternate"], False),
            (paired, "brush", ["--access-audit", "--client", "alternate"], False),
            ({**paired, **legacy}, "brush", ["--access-audit"], False),
        ):
            project = SimpleNamespace(access=None, tools=None, shell=declared)
            dest = self.work / "kit"
            with self.subTest(declared=declared, flags=flags, callbacks=tuple(callbacks)), \
                    redirect_stderr(io.StringIO()), \
                    patch.object(sys, "argv", ["builder", str(dest), *common, *flags]), \
                    patch("workstation_system.compile_project", return_value=project), \
                    patch.object(console_install, "base", side_effect=ReachedBase) as base:
                if accepted:
                    with self.assertRaises(ReachedBase):
                        console_install.main(**callbacks)
                    base.assert_called_once()
                else:
                    with self.assertRaises(SystemExit) as failure:
                        console_install.main(**callbacks)
                    self.assertEqual(failure.exception.code, 2)
                    base.assert_not_called()
                self.assertFalse(dest.exists())

    def test_default_kit_and_snapshot_selection(self):
        build = self.work
        previous = build / "workstation-7.4"
        previous.mkdir()
        self.assertIsNone(default.edition(build, None, None))
        latest = build / "next-r18-7.4/kit"
        latest.mkdir(parents=True)
        self.assertEqual(default.edition(build, None, None), "system-r18")
        self.assertEqual(default.edition(build, "new", None), "system-r18")
        self.assertFalse((build / "workstation").exists())
        with self.assertRaisesRegex(ValueError, "VM name"):
            default.edition(build, "../other", None)
        state = build / "workstation"
        state.mkdir(mode=0o700)
        with saved.directory(state, "demo", create=True):
            pass
        disk = state / "console-vms/demo/disk.nx"
        backup = build / "copy.nx"
        template = bytes(range(32))
        # Neither path has a valid ISO. The selection step should only
        # consult the old manifest, even on a half-complete r18 build.
        manifest = {"workstation": {"details": {"esp": {"sha256": bytes(32).hex()}}}}
        (previous / "BUILD.json").write_text(json.dumps(manifest))
        for kind, location in (("saved", disk), ("restore", backup)):
            source = backup if kind == "restore" else None
            for digest, expected in ((template, "system-r18"), (bytes(32), None)):
                payload = saved.MAGIC + digest
                location.write_bytes(payload)
                location.chmod(0o600)
                self.assertEqual(default.edition(build, "demo", source), expected)
                self.assertEqual(location.read_bytes(), payload)
        (previous / "BUILD.json").write_text("broken")
        self.assertEqual(default.edition(build, "demo", None), "system-r18")

    def test_preserve_r18_on_installing_r19(self):
        older = self.work / "next-r18-7.4/kit"
        older.mkdir(parents=True)
        newer = self.work / "next-r19-7.4/kit"
        newer.mkdir(parents=True)
        self.assertEqual(default.edition(self.work, None, None), "system-r19")
        self.assertEqual(default.edition(self.work, "new", None), "system-r19")
        state = self.work / "workstation"
        state.mkdir(mode=0o700)
        with saved.directory(state, "demo", create=True):
            pass
        disk = state / "console-vms/demo/disk.nx"
        backup = self.work / "backup.nx"
        digest = bytes(range(32))
        manifest = {"workstation": {"details": {"esp": {"sha256": digest.hex()}}}}
        (older / "BUILD.json").write_text(json.dumps(manifest))
        (newer / "BUILD.json").write_text("unfinished")
        for location, source in ((disk, None), (backup, backup)):
            for template, expected in ((digest, "system-r18"), (bytes(32), "system-r19")):
                data = saved.MAGIC + template
                location.write_bytes(data)
                location.chmod(0o600)
                self.assertEqual(default.edition(self.work, "demo", source), expected)
                self.assertEqual(location.read_bytes(), data)

    def test_r21_preserves_prior_templates(self):
        for version in (18, 19, 20, 21):
            kit = self.work / f"next-r{version}-7.4/kit"
            kit.mkdir(parents=True)
            template = bytes([version]) * 32
            manifest = {"workstation": {"details": {"esp": {"sha256": template.hex()}}}}
            (kit / "BUILD.json").write_text(json.dumps(manifest))
        self.assertEqual(default.edition(self.work, None, None), "system-r21")
        archive = self.work / "prior.nx"
        for version in (18, 19, 20, 21):
            data = saved.MAGIC + bytes([version]) * 32
            archive.write_bytes(data)
            archive.chmod(0o600)
            self.assertEqual(default.edition(self.work, "demo", archive), f"system-r{version}")
            self.assertEqual(archive.read_bytes(), data)

    def test_new_arven_kit_preserves_a_saved_template(self):
        latest = self.work / "arven-7.4/kit"
        latest.mkdir(parents=True)
        old = self.work / "next-r21-7.4/kit"
        old.mkdir(parents=True)
        old_hash = bytes([21]) * 32
        (old / "BUILD.json").write_text(json.dumps(
            {"workstation": {"details": {"esp": {"sha256": old_hash.hex()}}}}))
        self.assertEqual(default.edition(self.work, None, None), "arven")
        self.assertEqual(default.edition(self.work, "new", None), "arven")
        prior = self.work / "before.nx"
        content = saved.MAGIC + old_hash
        prior.write_bytes(content)
        prior.chmod(0o600)
        self.assertEqual(default.edition(self.work, "old", prior), "system-r21")
        self.assertEqual(prior.read_bytes(), content)

    def test_invalid_snapshot(self):
        (self.work / "workstation-7.4").mkdir()
        (self.work / "next-r18-7.4/kit").mkdir(parents=True)
        archive = self.work / "broken.nx"
        archive.write_bytes(b"bad")
        archive.chmod(0o600)
        with self.assertRaises(ValueError):
            default.edition(self.work, "new", archive)
        link = self.work / "link.nx"
        link.symlink_to(archive)
        with self.assertRaises(OSError):
            default.edition(self.work, "new", link)
        self.assertFalse((self.work / "workstation").exists())


if __name__ == "__main__":
    unittest.main()
