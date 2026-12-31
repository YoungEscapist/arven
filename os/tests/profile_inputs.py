#!/usr/bin/env python3
"""Check bounded, read-only inspection of the exact initramfs files used by a user plan."""
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import image  # noqa: E402
import profile_plan as plan  # noqa: E402
import profile_runner  # noqa: E402


class ProfileInputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.archive = self.work / "sample.pyz"
        with zipfile.ZipFile(self.archive, "x") as archive:
            archive.comment = plan.guest.START_PROFILE + b"0" * 64
            archive.writestr("__main__.py", 'raise ValueError("archive code executed")')
        self.base = dict.fromkeys(plan.BASE, b"boot")
        self.extra = dict.fromkeys(plan.PERSONAL, b"profile")

    def cpio(self, files):
        with tempfile.TemporaryDirectory(dir=self.work) as tmp:
            tree, out = Path(tmp) / "tree", Path(tmp) / "layer.cpio"
            tree.mkdir()
            for name, value in files.items():
                dest = tree / os.fsdecode(name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if value is None:
                    dest.symlink_to(self.work / "never follow")
                else:
                    dest.write_bytes(value)
            image.cpio(tree, out)
            return out.read_bytes()

    def layers(self, home=None):
        data = {part: self.cpio(self.base if part == "packages" else {}) for part in image.parts}
        meta = {"objects": {key: hashlib.sha256(chunk).hexdigest() for key, chunk in data.items()}}
        sizes = {}
        if home is not None:
            data["home"] = self.cpio(home)
            sizes["home"] = len(data["home"])
        data["profile"] = self.cpio(self.extra)
        sizes["profile"] = len(data["profile"])
        return b"".join(data.values()), meta, sizes

    def test_only_named_regular_inputs_survive_inspection(self):
        self.extra[b"misc/file"] = None
        self.extra[b"unrelated"] = b"not needed"
        self.assertEqual(plan.collect(*self.layers({b"home-client": b"client"})),
                         {name: b"boot" for name in plan.BASE} | {name: b"profile" for name in plan.PERSONAL})

    def test_the_last_layer_wins_for_programs_but_not_for_protected_inputs(self):
        programs = plan.Programs()
        self.base[b"bin/sh"] = None
        self.base[b"bin/tool"] = b"before"
        self.extra[b"bin/sh"] = b"replacement"
        self.extra[b"bin/tool"] = None
        plan.collect(*self.layers(), programs=programs)
        self.assertNotIn("/bin/sh", programs.links)
        self.assertIn("/bin/tool", programs.links)
        self.assertNotIn("before", str(programs.modes))
        for size in (0, 4096):
            with self.assertRaisesRegex(ValueError, "guest link"):
                programs.record(b"bin/test", 0o120777, b"", 0, size)

    def test_home_overlay_does_not_change_the_standalone_index(self):
        self.base[b"bin/tool"] = b"before"
        data = self.layers({b"bin/tool": None, b"bin/home": b"client"})
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                programs = plan.Programs()
                plan.collect(*data, programs=programs, include_home=enabled)
                self.assertEqual("/bin/tool" in programs.links, enabled)
                self.assertEqual("/bin/home" in programs.modes, enabled)
                self.assertIn("/bin/tool", programs.modes)

    def test_command_records_are_complete_and_do_not_leak_extra_fields(self):
        programs = plan.Programs()
        self.assertEqual(programs.check("target", ""), [])
        self.assertEqual(programs.check("target", "job\tstop_exec\t/home/demo/tool\n"), ["job stop_exec"])
        for bad in ("job\texec\t/bin/SECRET", "job\texec\t/bin/test\tSECRET\n", "\n",
                    "job\tphase\t/SECRET\n", "job\texec\tSECRET\n", "job\texec\t/bin/\x00SECRET\n"):
            with self.subTest(row=bad):
                with self.assertRaisesRegex(ValueError, "record from nith") as error:
                    programs.check("target", bad)
                self.assertNotIn("SECRET", str(error.exception))

    def test_missing_empty_linked_and_oversized_inputs(self):
        for bad in (None, b"", b"x" * (plan.local_index.MAX + 1)):
            self.extra[plan.TEMPLATE] = bad
            with self.assertRaises(ValueError):
                plan.collect(*self.layers())
        del self.extra[plan.TEMPLATE]
        with self.assertRaises(ValueError):
            plan.collect(*self.layers())

    def test_wrong_layer_duplicate_or_redirected_parent(self):
        for home in ({plan.SERVICES: b"replacement"}, {plan.AVAILABLE: b"alternate"}, {b"etc/nit": None}):
            with self.assertRaises(ValueError):
                plan.collect(*self.layers(home))
        self.base[plan.AVAILABLE] = self.extra.pop(plan.AVAILABLE)
        with self.assertRaises(ValueError):
            plan.collect(*self.layers())

    def test_wrong_layer_sizes_checksums_and_trailing_data(self):
        data, meta, lengths = self.layers()
        for content in (data[:-512], data + self.cpio({})):
            with self.assertRaises(ValueError):
                plan.collect(content, meta, lengths)
        with self.assertRaises(ValueError):
            plan.collect(data, meta, {"profile": lengths["profile"] + 512})
        meta["objects"]["etc"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "checksum"):
            plan.collect(data, meta, lengths)

    def test_pinned_archive_cannot_change_mid_plan(self):
        for action in ("replace", "modify"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "changed while reading"):
                with profile_runner.reader(self.archive):
                    if action == "replace":
                        tmp = self.archive.with_suffix(".other")
                        tmp.write_bytes(self.archive.read_bytes())
                        os.replace(tmp, self.archive)
                    else:
                        with self.archive.open("ab") as stream:
                            stream.write(b"\n")

    def test_second_target_failure_does_not_publish_first(self):
        output = io.StringIO()
        with patch.object(plan, "read_target", return_value={}), \
                patch.object(plan, "trusted_pool", return_value=(["hello", "ripgrep"], {})), \
                patch.object(plan, "transition", side_effect=[["private partial plan"], ValueError("ARM rejected")]), \
                redirect_stdout(output), self.assertRaisesRegex(ValueError, "ARM rejected"):
            plan.report(self.work, None, self.archive, b"", {"hello": "required"}, saved=False)
        self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
