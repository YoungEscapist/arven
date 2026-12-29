#!/usr/bin/env python3
"""Check the package selection boundary without storing a VM, fetching data or running a guest."""
from contextlib import ExitStack, redirect_stdout
import io
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import image  # noqa: E402
import local_index  # noqa: E402
import profile_project as project  # noqa: E402
import user_pool  # noqa: E402


class ProfileProject(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="user draft "))).resolve()
        self.home = self.work / "private"
        self.home.mkdir(mode=0o700)
        self.config = self.home / "команды.nith"
        self.config.write_bytes(b"# This stays private.\r\n" + (root / "configs/user/report.nith").read_bytes())
        self.config.chmod(0o600)
        (self.home / "catalog.lock").write_text("untrusted neighbour")
        self.before = {path.name: path.read_bytes() for path in self.home.iterdir()}
        self.host = Path(os.environ.get("NITH_PROFILE_HOST", root / "build/nith-profile-host"))
        self.compiler = Path(os.environ.get("NIXITH_PROFILE_BIN", root / "build/profile-bin")) / "nith"
        self.output = self.work / "my archive.pyz"
        self.state = self.work / "state"
        self.registry = self.work / "catalogues"
        stack.enter_context(patch.dict(os.environ, NIXITH_CATALOGS=str(self.registry)))
        stack.enter_context(redirect_stdout(io.StringIO()))

    def prepare(self, config=None, names=None, *, fetch=False):
        stage = Path(tempfile.mkdtemp(dir=self.work))
        return project.prepare(stage, config, names, self.host, self.compiler, no_nix=True, fetch=fetch)

    def test_only_names_reach_the_builder(self):
        with patch.object(project.user_image, "pack") as pack, patch.object(project.cache, "check") as fetch:
            args = type("Options", (), dict(output=self.output, state=self.state, config=self.config,
                                              packages=None, no_nix=True, fetch=False))
            self.assertEqual(project.build(args), 0)
            pack.assert_called_once()
            fetch.assert_not_called()
            self.assertNotIn(str(self.config), str(pack.call_args))
            plan = pack.call_args.kwargs["selection"]
            self.assertEqual(set(vars(plan)), {"names", "boot"})
            self.assertEqual(plan.names, user_pool.PROGRAMS)
            self.assertTrue(all(not path.exists() for path in plan.boot.values()))
        self.assertEqual({p.name: p.read_bytes() for p in self.home.iterdir()}, self.before)
        self.assertFalse(any(p.exists() for p in (self.registry, self.output, self.state)))

    def test_no_evaluator_or_fetch_for_the_builtin_pool(self):
        with patch.object(local_index, "generate", side_effect=AssertionError("unexpected evaluator")), \
                patch.object(project.cache, "check", side_effect=AssertionError("unexpected fetch")):
            a = self.prepare(config=self.config)
            b = self.prepare(names=["hello", "jq"])
        self.assertEqual(a.names, b.names)
        for target in local_index.TARGETS:
            self.assertEqual(a.boot[target].read_bytes(), b.boot[target].read_bytes())
            self.assertEqual(a.boot[target].read_bytes(), (root / (
                "build/user/nit.lock" if target == "x86_64-linux" else "build/user-arm64/nit.lock")).read_bytes())
        self.assertFalse(self.registry.exists())

    def test_both_drafts_check_before_fetch(self):
        order = []
        check = project.check_draft

        def verify(folder, compiler, draft, target, files):
            order.append(("check", target))
            return check(folder, compiler, draft, target, files)

        def fetch(enabled, *, lock, target):
            self.assertTrue(enabled)
            self.assertEqual(lock.name, "catalog.lock")
            self.assertEqual(tuple(project.guest.selection(lock.read_bytes(), target)[2]), user_pool.PROGRAMS)
            order.append(("fetch", target))

        with patch.object(project, "check_draft", verify), patch.object(project.cache, "check", fetch):
            self.prepare(config=self.config, fetch=True)
        self.assertEqual(order, [(action, target) for action in ("check", "fetch") for target in local_index.TARGETS])

    def test_reject_invalid_selectors_and_unknown_programs(self):
        with patch.object(project.cache, "check", side_effect=AssertionError("unexpected fetch")):
            for names in (None, [], ["busybox"], ["hello", "hello"], ["-bad"], ["a.b"], ["one/more"],
                          [f"n{i}" for i in range(124)], ["notlocallysigned"]):
                with self.subTest(names=names), self.assertRaises(ValueError):
                    self.prepare(names=names, fetch=True)
            with self.assertRaises(ValueError):
                self.prepare(config=self.config, names=["fd"])
            with patch.dict(os.environ, NIT_PUBKEY="untrusted"), self.assertRaises(ValueError):
                self.prepare(names=["jq"])
        self.assertFalse(self.registry.exists())

    def test_no_signing_or_fetch_for_an_unusable_draft(self):
        missing = self.before[self.config.name].replace(b"hello, ripgrep, jq", b"ripgrep, jq")
        with patch.object(project.cache, "check", side_effect=AssertionError("unexpected fetch")):
            self.config.write_bytes(missing)
            with self.assertRaisesRegex(ValueError, "hello and ripgrep"):
                self.prepare(config=self.config, fetch=True)
            self.config.unlink()
            self.config.symlink_to(self.home / "catalog.lock")
            with self.assertRaises(ValueError):
                self.prepare(config=self.config, fetch=True)
        self.assertFalse(self.registry.exists())

    def test_cli_exclusions_and_output_protection(self):
        def cli(*args):
            p = sp.run([sys.executable, root / "nixith-vm", "--state", self.state, "profile", *args],
                       env=dict(os.environ, HOME=str(self.work), PYTHONDONTWRITEBYTECODE="1"),
                       stdin=sp.DEVNULL, capture_output=True, timeout=15, cwd=self.work)
            self.assertNotIn(b"Traceback", p.stderr)
            self.assertNotEqual(p.returncode, 0, p.stdout)

        for flags in ([], ["--config", self.config, "--packages", "hello"], ["--packages", "busybox"],
                      ["--packages", "no-local-record", "--no-nix"], ["--system", "x86_64-linux"]):
            cli(self.output, *flags)
        cli(self.state / "output.pyz", "--packages", "hello")
        cli(self.work / "profile.txt", "--packages", "hello")
        self.assertFalse(self.output.exists() or self.state.exists() or self.registry.exists())
        self.output.write_bytes(b"keep")
        cli(self.output, "--config", self.config, "--fetch")
        self.assertEqual(self.output.read_bytes(), b"keep")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
