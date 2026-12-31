#!/usr/bin/env python3
"""Check the exact interactive PATH requested in Nith before assembling any ISO."""
from argparse import ArgumentParser
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import workstation_system as system
import workstation_uutils as uu


class Commands(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.config = self.work / "tools.nith"
        self.root = self.work / "root"
        self.meta = self.root / "etc/nixith"
        self.meta.mkdir(parents=True)

    def plan(self, names):
        self.config.write_bytes(b"# ignored private comment\n" + uu.document(names))
        return uu.compile_profile(NITH, self.config)

    def test_reference_and_current_profile(self):
        full = uu.compile_profile(NITH, ROOT / "configs/console/uutils.nith")
        self.assertEqual(uu.selected(full), uu.WITH_FILES)
        chosen = uu.compile_profile(NITH, PROFILE)
        self.assertEqual(self.plan(uu.selected(chosen)), chosen)

    def test_filesystem_profile(self):
        plan = uu.compile_profile(NITH, ROOT / "configs/console/next-tools.nith")
        self.assertEqual(len(uu.WITH_FILESYSTEM), 64)
        self.assertEqual(uu.selected(plan), uu.WITH_FILESYSTEM)
        self.assertEqual(set(uu.WITH_FILESYSTEM) - set(uu.WITH_FILES),
                         {"install", "link", "mkfifo", "truncate", "unlink"})
        self.assertEqual(uu.stage(self.root, plan=plan), uu.SHELL)
        installed = self.root / "libexec/uutils"
        self.assertEqual(set(os.listdir(installed)), set(uu.WITH_FILESYSTEM) | {"coreutils"})
        for name in uu.FILESYSTEM_COMMANDS:
            self.assertEqual((installed / name).readlink(), Path("coreutils"))
        self.assertFalse((self.root / "bin").exists())

    def test_listing_profile(self):
        plan = uu.compile_profile(NITH, ROOT / "configs/console/next-listing.nith")
        self.assertEqual(len(uu.WITH_LISTING), 69)
        self.assertEqual(uu.selected(plan), uu.WITH_LISTING)
        self.assertEqual(set(uu.WITH_LISTING) - set(uu.WITH_FILESYSTEM),
                         {"dir", "dircolors", "pathchk", "pr", "vdir"})
        self.assertEqual(uu.stage(self.root, plan=plan), uu.SHELL)
        installed = self.root / "libexec/uutils"
        self.assertEqual(set(os.listdir(installed)), set(uu.WITH_LISTING) | {"coreutils"})
        for name in uu.LISTING_COMMANDS:
            self.assertEqual((installed / name).readlink(), Path("coreutils"))
        self.assertFalse((self.root / "bin").exists())

    def test_calculation_profile(self):
        plan = uu.compile_profile(NITH, ROOT / "configs/console/next-utilities.nith")
        self.assertEqual(len(uu.WITH_CALCULATION), 74)
        self.assertEqual(uu.selected(plan), uu.WITH_CALCULATION)
        self.assertEqual(set(uu.WITH_CALCULATION) - set(uu.WITH_LISTING),
                         {"expr", "sha224sum", "sha384sum", "shuf", "sum"})
        self.assertEqual(uu.stage(self.root, plan=plan), uu.SHELL)
        installed = self.root / "libexec/uutils"
        self.assertEqual(set(os.listdir(installed)), set(uu.WITH_CALCULATION) | {"coreutils"})
        for name in uu.CALCULATION_COMMANDS:
            self.assertEqual((installed / name).readlink(), Path("coreutils"))
        self.assertFalse((self.root / "bin").exists())

    def test_process_profile(self):
        plan = uu.compile_profile(NITH, ROOT / "configs/console/next-network.nith")
        self.assertEqual(len(uu.WITH_PROCESS), 79)
        self.assertEqual(uu.selected(plan), uu.WITH_PROCESS)
        self.assertEqual(set(uu.WITH_PROCESS) - set(uu.WITH_CALCULATION),
                         {"nice", "nohup", "sleep", "timeout", "uptime"})
        self.assertEqual(uu.stage(self.root, plan=plan), uu.SHELL)
        installed = self.root / "libexec/uutils"
        self.assertEqual(set(os.listdir(installed)), set(uu.WITH_PROCESS) | {"coreutils"})
        for name in uu.PROCESS_COMMANDS:
            self.assertEqual((installed / name).readlink(), Path("coreutils"))
        self.assertFalse((self.root / "bin").exists())

    def test_r13_profile(self):
        plan = uu.compile_profile(NITH, ROOT / "configs/console/next-r13.nith")
        self.assertEqual(len(uu.WITH_R13), 84)
        self.assertEqual(uu.selected(plan), uu.WITH_R13)
        self.assertEqual(set(uu.WITH_R13) - set(uu.WITH_PROCESS),
                         {"more", "ptx", "stty", "sync", "yes"})
        self.check_installed(plan, uu.WITH_R13)

    def test_r17_profile(self):
        plan = uu.compile_profile(NITH, ROOT / "configs/console/next-r17.nith")
        self.assertEqual(len(uu.REVIEWED), 90)
        self.assertEqual(uu.selected(plan), uu.REVIEWED)
        self.assertEqual(set(uu.REVIEWED) - set(uu.WITH_R13),
                         {"chgrp", "chown", "dd", "echo", "hostname", "printf"})
        self.check_installed(plan, uu.REVIEWED)

    def check_installed(self, plan, names):
        self.assertEqual(uu.stage(self.root, plan=plan), uu.SHELL)
        installed = self.root / "libexec/uutils"
        self.assertEqual(set(os.listdir(installed)), set(names) | {"coreutils"})
        binary = installed / "coreutils"
        self.assertTrue(binary.is_file())
        self.assertTrue(os.access(binary, os.X_OK))
        for name in names:
            link = installed / name
            self.assertEqual(link.readlink(), Path("coreutils"))
            self.assertTrue(link.samefile(binary))
        self.assertFalse((self.root / "bin").exists())

    def test_project_catalog(self):
        profiles = ROOT / "configs/console"
        projects = [
            (None, uu.WITH_PROCESS),
            (self.plan([]), uu.WITH_PROCESS),
            (self.plan(["cat", "od"]), uu.WITH_PROCESS),
            (uu.compile_profile(NITH, profiles / "next-network.nith"), uu.WITH_PROCESS),
            (uu.compile_profile(NITH, profiles / "next-r13.nith"), uu.WITH_R13),
            (uu.compile_profile(NITH, profiles / "next-r17.nith"), uu.REVIEWED),
            (self.plan(["yes", "dd", "id"]), uu.REVIEWED),
        ]
        for name in uu.R13_COMMANDS:
            projects.append((self.plan([name]), uu.WITH_R13))
        for name in uu.R17_COMMANDS:
            projects.append((self.plan([name]), uu.REVIEWED))
        for index, (plan, expected) in enumerate(projects):
            with self.subTest(plan=plan):
                root = self.work / str(index)
                meta = root / "etc/nixith"
                meta.mkdir(parents=True)
                sources = {"workstation.nith": (profiles / "workstation.nith").read_bytes(),
                           "next.nith": system.document("nixith", "console", {}, plan, None, {})}
                project = system.Project(b"", {}, sources, plan, None, None)
                project.install(root, "system")
                self.assertEqual(uu.catalog(plan), expected)
                self.assertEqual((meta / "uutils.available").read_bytes(),
                                 "".join(name + "\n" for name in expected).encode("ascii"))

    def test_partial_r13_selection(self):
        plan = self.plan(["stty", "cat"])
        self.assertEqual(uu.stage(self.root, plan=plan), uu.SHELL)
        installed = self.root / "libexec/uutils"
        self.assertEqual(set(os.listdir(installed)), {"cat", "stty", "coreutils"})
        self.assertEqual((installed / "stty").readlink(), Path("coreutils"))
        self.assertEqual((self.meta / "uutils.plan").read_bytes(), plan)

    def test_partial_r17_selection(self):
        plan = self.plan(["stty", "echo", "dd"])
        self.check_installed(plan, ("dd", "echo", "stty"))
        self.assertEqual((self.meta / "uutils.plan").read_bytes(), plan)
        self.assertEqual(uu.compile_profile(NITH, self.meta / "uutils.nith"), plan)

    def test_reference_is_a_snapshot(self):
        raw = self.plan(["sha512sum", "cat", "od"])
        self.assertEqual(raw, b"nith-uutils-1\ncommand\tcat\ncommand\tod\ncommand\tsha512sum\n")
        self.plan(["env"])
        self.assertEqual(uu.stage(self.root, plan=raw), uu.SHELL)
        installed = self.root / "libexec/uutils"
        self.assertEqual(sorted(os.listdir(installed)), ["cat", "coreutils", "od", "sha512sum"])
        for name in ("cat", "od", "sha512sum"):
            self.assertEqual((installed / name).readlink(), Path("coreutils"))
        self.assertEqual((self.meta / "uutils.plan").read_bytes(), raw)
        self.assertEqual((self.meta / "coreutils").read_text(), "uutils 0.13.0\ncat od sha512sum\n")
        exported = self.meta / "uutils.nith"
        self.assertNotIn(b"private", exported.read_bytes())
        self.assertEqual(uu.compile_profile(NITH, exported), raw)
        self.assertFalse((self.root / "bin").exists())

    def test_empty_never_stages_a_binary(self):
        empty = self.plan([])
        with patch.dict(os.environ, UUTILS_COREUTILS="/missing/utility"):
            self.assertEqual(uu.stage(self.root, plan=empty), b"")
        self.assertEqual(set(os.listdir(self.meta)), {"uutils.nith", "uutils.plan"})
        self.assertFalse((self.root / "libexec").exists())
        self.assertEqual(uu.compile_profile(NITH, self.meta / "uutils.nith"), uu.HEADER)

    def test_name_and_format_refusals(self):
        for names in (["cat", "cat"], ["yes", "yes"], ["dd", "dd"], ["more", "less"], ["unsupported"],
                      ["../bin/sh"], ["coreutils"], ["sh"]):
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.plan(names)
        for data in (b"", b"nith-uutils-2\n", b"command\tcat\n", uu.HEADER + b"cat\n",
                     uu.HEADER + b"command\tod\ncommand\tcat\n", uu.HEADER + b"command\tod\n" * 2,
                     uu.HEADER + b"command\tcat", uu.HEADER + b"command\tcat\r\n",
                     uu.HEADER + b"command\tmore\ncommand\tsh\n",
                     uu.HEADER + b"command\t../sh\n", uu.HEADER + b"command\tcat\x00\n",
                     uu.HEADER + b"command\t\xff\n", uu.HEADER + b"command\tcat\tid\n"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                uu.stage(self.root, plan=data)
            with self.subTest(data=data), self.assertRaises(ValueError):
                uu.catalog(data)
        self.assertFalse(any(self.meta.iterdir()))
        self.assertFalse((self.root / "libexec").exists())

    def test_unavailable_or_ambiguous(self):
        raw = self.plan(["cat", "more"])
        with patch.object(uu.image, "run", return_value="cat\n"), self.assertRaises(ValueError):
            uu.stage(self.root, plan=raw)
        with patch.object(uu, "DIGEST", "invalid"), patch.object(uu.image, "run") as run:
            with self.assertRaises(ValueError):
                uu.stage(self.root, plan=raw)
            run.assert_not_called()
        for choice in ("extra", "files"):
            with self.assertRaises(ValueError):
                uu.stage(self.root, plan=raw, **{choice: True})
        self.assertFalse(any(self.meta.iterdir()))
        self.assertFalse((self.root / "libexec").exists())

    def test_installer_options_do_not_override_each_other(self):
        target = self.work / "new"
        for name in ("console_install.py", "make_workstation.py"):
            script = ROOT / "tools" / name
            select = ["--uutils-profile", PROFILE]
            common = ["--workstation"] if name == "console_install.py" else []
            for other in (["--uutils"], ["--uutils-extra"], select):
                result = sp.run([sys.executable, script, target, *common, *select, *other],
                                capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(b"--uutils-profile", result.stderr)
                self.assertFalse(target.exists())


if __name__ == "__main__":
    parser = ArgumentParser(allow_abbrev=False)
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--profile", type=Path, default=ROOT / "configs/console/uutils.nith")
    args = parser.parse_args()
    NITH, PROFILE = args.nith, args.profile
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal build account")
    unittest.main(argv=[sys.argv[0]])
