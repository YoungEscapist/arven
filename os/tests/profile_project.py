#!/usr/bin/env python3
"""Check the package selection boundary without storing a VM, fetching data or running a guest."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import struct
import subprocess as sp
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import home_store  # noqa: E402
import image  # noqa: E402
import local_index  # noqa: E402
import make_user_profile  # noqa: E402
import profile_project as project  # noqa: E402
import user_pool  # noqa: E402


def snapshot(profile):
    records = [(b"catalog.lock", b"untrusted"), (b"profile.nith", profile), (b"secret", b"do not unpack")]
    return b"NXHOME1\n" + struct.pack(">I", len(records)) + b"".join(
        struct.pack(">BHI", 1, len(name), len(body)) + name + body for name, body in records)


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
        self.store = self.work / "версии"
        self.registry = self.work / "catalogues"
        stack.enter_context(patch.dict(os.environ, NIXITH_CATALOGS=str(self.registry)))
        stack.enter_context(redirect_stdout(io.StringIO()))

    def prepare(self, config=None, names=None, *, fetch=False):
        stage = Path(tempfile.mkdtemp(dir=self.work))
        return project.prepare(stage, config, names, self.host, self.compiler, no_nix=True, fetch=fetch)

    def from_store(self, restore=None, *, fetch=False, nixpkgs=False):
        args = SimpleNamespace(output=self.output, state=self.state, config=None, packages=None,
                               home=self.store, restore=restore, no_nix=True, fetch=fetch, nixpkgs=nixpkgs)
        return project.build(args)

    def test_old_and_latest_use_only_the_saved_profile(self):
        old = self.config.read_bytes()
        new = (root / "configs/user/profile.nith").read_bytes()
        with home_store.Store(self.store) as store:
            store.publish(snapshot(old))
            store.publish(snapshot(new))
        before = {p.name: p.read_bytes() for p in self.store.iterdir()}
        run = image.run
        for number, expected in ((None, new), (1, old)):
            def inspect(host, action, *rest):
                # Even the very first external tool can acquire the same store lock.
                with home_store.Store(self.store) as session:
                    self.assertEqual(session.latest, 2)
                if action == "requests":
                    path = rest[-1]
                    self.assertEqual(list(path.parent.iterdir()), [path])
                    self.assertEqual(path.read_bytes(), expected)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                return run(host, action, *rest)

            with self.subTest(generation=number), patch.object(image, "run", inspect), \
                    patch.object(project.user_image, "pack") as pack, patch.object(project.cache, "check") as fetch:
                self.assertEqual(self.from_store(number, fetch=True), 0)
                pack.assert_called_once()
                self.assertEqual(fetch.call_count, 2)
                self.assertIsNone(pack.call_args.kwargs["candidates"])
                self.assertNotIn(str(self.store), str(pack.call_args))
                selection = pack.call_args.kwargs["selection"]
                self.assertEqual(set(vars(selection)), {"names", "boot"})
                self.assertEqual(selection.names, user_pool.PROGRAMS)
                self.assertTrue(all(not path.exists() for path in selection.boot.values()))
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.store.iterdir()})
        self.assertEqual(set(self.work.iterdir()), {self.store, self.home})

    def test_saved_copy_is_stable_when_another_session_saves(self):
        original = self.config.read_bytes()
        with home_store.Store(self.store) as store:
            store.publish(snapshot(original))
        checked = []

        def verify(folder, compiler, draft, target, files):
            if not checked:
                with home_store.Store(self.store) as store:
                    store.publish(snapshot(b"new draft"))
            self.assertEqual(draft, original)
            checked.append(target)

        message = io.StringIO()
        with patch.object(project, "check_draft", verify), patch.object(project.user_image, "pack") as pack, \
                redirect_stderr(message):
            self.assertEqual(self.from_store(), 0)
            pack.assert_called_once()
        self.assertIn("--restore 1", message.getvalue())
        self.assertNotIn("--restore 2", message.getvalue())
        self.assertEqual(checked, list(local_index.TARGETS))

    def test_reject_unavailable_generation_or_malformed_snapshot_before_tools(self):
        with patch.object(image, "run", side_effect=AssertionError("unexpected parser")), \
                patch.object(project.cache, "check", side_effect=AssertionError("unexpected fetch")), \
                patch.object(project.user_image, "pack", side_effect=AssertionError("unexpected archive")):
            with self.assertRaises(ValueError):
                self.from_store(fetch=True)
            self.assertFalse(self.store.exists())
            with home_store.Store(self.store) as store:
                store.publish(snapshot(self.config.read_bytes()))
                with self.assertRaisesRegex(ValueError, "already in use"):
                    self.from_store(fetch=True)
            for number in (0, -1, 2):
                with self.subTest(generation=number), self.assertRaises(ValueError):
                    self.from_store(number, fetch=True)
            for bad in (b"truncated", b"NXHOME1\n\0\0\0\0", snapshot(b"ok") + b"trailing",
                        snapshot(b"\xff"), snapshot(b"a\0b"), snapshot(b" \r\n"), snapshot(b"#" * ((2 << 20) + 1))):
                with home_store.Store(self.store) as store:
                    store.publish(bad)
                with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                    self.from_store(fetch=True)
        self.assertFalse(self.output.exists() or self.registry.exists())

    def test_bad_checksum_does_not_replace_latest_with_an_earlier_version(self):
        with home_store.Store(self.store) as store:
            store.publish(snapshot(self.config.read_bytes()))
            store.publish(snapshot(b"corrupt"))
        latest = next(self.store.glob("00000002-*.nxh"))
        latest.write_bytes(snapshot(b"changed"))
        with patch.object(project.user_image, "pack") as pack, patch.object(project.cache, "check") as fetch:
            with self.assertRaisesRegex(ValueError, "checksum"):
                self.from_store(fetch=True)
            fetch.assert_not_called()
            pack.assert_not_called()
            self.assertEqual(self.from_store(1), 0)
            pack.assert_called_once()
        self.assertEqual(latest.read_bytes(), snapshot(b"changed"))

    def test_discovery_uses_the_matching_clients_and_parser(self):
        with patch.dict(os.environ), patch.object(project.user_image, "pack") as pack, \
                patch.object(project.name_snapshot, "verified", return_value=b"pinned") as verified, \
                patch.object(project, "prepare") as prepare:
            for name in ("NIXITH_PROFILE_BIN", "NIXITH_PROFILE_ARM_BIN", "NITH_PROFILE_HOST"):
                os.environ.pop(name, None)
            self.assertEqual(self.from_store(nixpkgs=True), 0)
            programs = root / "build/discover-bin"
            self.assertEqual(prepare.call_args.args[3:5], (root / "build/nith-profile-host", programs / "nith"))
            self.assertEqual(pack.call_args.kwargs["profile"][:2], (programs, root / "build/arm-discover-bin"))
            self.assertEqual(pack.call_args.kwargs["candidates"], b"pinned")
            verified.assert_called_once_with(local_index.names_path(image))
            os.environ["NITH_PROFILE_HOST"] = str(self.host)
            self.assertEqual(self.from_store(nixpkgs=True), 0)
            self.assertEqual(prepare.call_args.args[3], self.host)

    def test_export_interface_must_match_the_personal_client(self):
        programs = self.work / "bin"
        programs.mkdir()
        (programs / "nith").write_bytes(b"profile --system")
        (programs / "nixith").write_bytes(b"old personal client")
        make_user_profile.check_clients(self.work)
        (programs / "nixith").write_bytes(b"missing or non-executable guest program")
        with self.assertRaisesRegex(ValueError, "nith profile --commands"):
            make_user_profile.check_clients(self.work)
        (programs / "nith").write_bytes(b"profile [--commands] --system")
        make_user_profile.check_clients(self.work)

    def test_guest_explanation_command_needs_a_matching_compiler(self):
        programs = self.work / "bin"
        programs.mkdir()
        (programs / "nixith").write_bytes(b"nixith why [--draft] NAME")
        (programs / "nith").write_bytes(b"profile [--commands] --system")
        with self.assertRaisesRegex(ValueError, "nith why"):
            make_user_profile.check_clients(self.work)
        (programs / "nith").write_bytes(b"why [--compiled] FILE UNIT")
        make_user_profile.check_clients(self.work)

    def test_live_and_boot_commands_require_a_matching_compiler(self):
        programs = self.work / "bin"
        programs.mkdir()
        (programs / "nixith").write_bytes(b"nixith enable NAME...")
        guide = programs / "interactive"
        guide.write_text("Services   svc list\n")
        flags = [b"autostart FILE (enable|disable)", b"ps --socket PATH [NAME]"]
        for flag in flags:
            (programs / "nith").write_bytes(flag)
            with self.assertRaisesRegex(ValueError, "autostart and ps"):
                make_user_profile.service_guide(self.work)
        (programs / "nith").write_bytes(b" ".join(flags))
        make_user_profile.service_guide(self.work)
        self.assertIn("nixith ps worker", guide.read_text())
        self.assertIn("nixith disable NAME", guide.read_text())

    def test_discovery_layer_rejects_stale_or_path_leaking_programs(self):
        programs = self.work / "bin"
        programs.mkdir()
        (self.work / "etc/nit").mkdir(parents=True)
        guide = programs / "interactive"
        guide.write_text("Packages   nit list\n")
        pin = (image.nit / "catalog/names.pin").read_bytes().strip()
        good = {"nit": pin + b"\n--exact NAME...", "nith": b"add|remove|forget requests --user --roles",
                "nixith": b"nixith request NAME --exact"}
        for name, value in good.items():
            (programs / name).write_bytes(value)
        for name, value in (("nit", pin), ("nit", b"--exact NAME..."), ("nith", b"add|remove|forget"),
                            ("nixith", b"nixith request NAME"), ("nith", good["nith"] + os.fsencode(root / "src"))):
            with self.subTest(name=name), self.assertRaises(ValueError):
                (programs / name).write_bytes(value)
                make_user_profile.discover(self.work, b"pinned")
            (programs / name).write_bytes(good[name])
            self.assertFalse((self.work / "etc/nit/nixpkgs.names").exists())
            self.assertEqual(guide.read_text(), "Packages   nit list\n")
        make_user_profile.discover(self.work, b"pinned")
        self.assertIn("nixith requests", guide.read_text())
        self.assertEqual((self.work / "etc/nit/nixpkgs.names").read_bytes(), b"pinned")

    def test_bad_snapshot_fails_before_evaluation_and_fetch(self):
        names = self.work / "wrong.names"
        names.write_bytes(b"corrupt")
        with patch.dict(os.environ, NIT_NAMES=str(names)), \
                patch.object(project, "prepare", side_effect=AssertionError("unexpected evaluator")), \
                patch.object(project.user_image, "pack", side_effect=AssertionError("unexpected archive")):
            with self.assertRaisesRegex(ValueError, "differ from the pin"):
                self.from_store(nixpkgs=True, fetch=True)
        self.assertFalse(self.output.exists() or self.registry.exists())

    def test_old_or_unordered_role_output_cannot_be_misinterpreted(self):
        for bad in ("hello\nripgrep\n", "hello\tunknown\n", "hello\trequired\nhello\toptional\n",
                    "ripgrep\trequired\nhello\trequired\n", "hello\trequired\nripgrep\toptional\n"):
            with self.subTest(bad=bad), patch.object(project.image, "run", return_value=bad), \
                    patch.object(local_index, "generate", side_effect=AssertionError("unexpected signer")), \
                    self.assertRaises(ValueError):
                self.prepare(config=self.config)

    def inspect(self, *args, status=0):
        def contents():
            return {p.relative_to(self.work): (p.lstat().st_ino, p.lstat().st_ctime_ns)
                    for p in self.work.rglob("*")}
        before = contents()
        env = dict(os.environ, HOME=str(self.work), TMPDIR=str(self.work), PATH="",
                   PYTHONDONTWRITEBYTECODE="1", NITH_PROFILE_HOST=str(self.host))
        result = sp.run([sys.executable, root / "nixith-vm", "--state", self.state, "requests", *args],
                        stdin=sp.DEVNULL, capture_output=True, timeout=30, cwd=self.work, text=True, env=env)
        self.assertEqual(before, contents())
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("do not unpack", result.stdout + result.stderr)
        self.assertNotIn("This stays private", result.stdout + result.stderr)
        self.assertEqual(result.returncode, status, result.stderr)
        if status == 2:
            self.assertFalse(result.stdout)
        return result

    def test_read_only_request_roles_and_generations(self):
        original = self.config.read_bytes()
        custom = b'packages "catalog.lock" "native" [hello, ripgrep] optional [missingFromThisCatalogue]\n'
        with home_store.Store(self.store) as store:
            store.publish(snapshot(original))
            store.publish(snapshot(custom))
        first = self.inspect("--home", self.store, "--restore", "1", "--no-nix")
        self.assertIn("--restore 1", first.stderr)
        self.assertEqual(first.stdout, self.inspect("--config", self.config, "--no-nix").stdout)
        self.assertEqual(len(first.stdout.splitlines()), 11)
        self.assertEqual(first.stdout.count("required\tjq\t"), 2)
        self.assertEqual(first.stdout.count("optional\tfd\t"), 2)
        latest = self.inspect("--home", self.store, "--no-nix", status=1)
        self.assertIn("--restore 2", latest.stderr)
        self.assertEqual(latest.stdout.count("base\t"), 6)
        self.assertEqual(latest.stdout.count("optional\tmissingFromThisCatalogue\t-\t"), 2)
        self.assertEqual(latest.stdout.count("\tunknown\n"), 2)
        self.assertFalse(self.registry.exists() or self.state.exists())

    def test_total_counts_the_entire_pool_with_implicit_packages(self):
        # The draft omits optional names. The image still includes all five base programs.
        self.config.write_bytes(b'packages "catalog.lock" "native" [hello, ripgrep]\ntarget boot {}\n')
        with home_store.Store(self.store) as store:
            store.publish(snapshot(self.config.read_bytes()))
        with patch.dict(os.environ, METADATA=str(self.work / "no-cache")):
            output = self.inspect("--config", self.config, "--total", "--no-nix", status=1).stdout
            saved = self.inspect("--home", self.store, "--restore", "1", "--total", "--no-nix", status=1)
            self.assertEqual(output, saved.stdout)
            self.assertIn("--restore 1", saved.stderr)
            rows = output.splitlines()
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1:], [f"{target}\t5\tmissing-metadata\t-\t-\t-\t-\t-\t-\t-"
                                        for target in local_index.TARGETS])
        for args in (["--total", "--archive", self.output], ["--cache", "--total"]):
            self.inspect("--config", self.config, *args, status=2)

    def test_request_errors_never_issue_keys_or_partially_print(self):
        for args in ([], ["--home", self.store, "--restore", "0"], ["--home", self.store],
                     ["--config", self.config, "--restore", "1"], ["--config", self.config, "--home", self.store],
                     ["--config", self.config, "--fetch"], ["--packages", "hello"]):
            self.inspect(*args, status=2)
        self.config.write_bytes(b'packages "catalog.lock" "native" [ripgrep] optional [hello]\n')
        self.inspect("--config", self.config, "--no-nix", status=2)
        self.assertFalse(self.store.exists() or self.registry.exists() or self.state.exists())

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
            # Extra programs would normally ask the host to build a signed catalogue.
            self.config.write_bytes(missing.replace(b"[ripgrep, jq]", b"[ripgrep, jq, file]")
                                    .replace(b"optional [fd", b"optional [hello, fd"))
            with patch.object(local_index, "generate", side_effect=AssertionError("unexpected catalogue")):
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
        for options in (["--home", self.store], ["--home", self.store, "--restore", "0"],
                        ["--home", self.store, "--restore", "2", "--nixpkgs"],
                        ["--home", self.store, "--config", self.config],
                        ["--home", self.store, "--packages", "hello"],
                        ["--config", self.config, "--restore", "1"],
                        ["--packages", "hello", "--restore", "1"]):
            cli(self.output, *options)
        self.assertFalse(self.store.exists())
        with home_store.Store(self.store) as store:
            store.publish(snapshot(self.config.read_bytes()))
        cli(self.store / "output.pyz", "--home", self.store)
        self.assertFalse((self.store / "output.pyz").exists())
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
