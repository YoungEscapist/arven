#!/usr/bin/env python3
"""Check build-only arguments, planning and verified publication without booting."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

from boot import Serial  # noqa: F401  add the repository tools like the VM tests
import source_console as app
import source_try as trial


class BuildOnlyInputs(unittest.TestCase):
    TRY = ("--try", "choice.nxsrc", "--build-only")

    def cli(self, *args):
        with patch.object(sys, "argv", ["source-lab", *args]):
            return app.cli()[1]

    def test_build_only_destinations_and_selectors(self):
        plan = self.cli(*self.TRY, "--plan")
        self.assertTrue(plan.build_only)
        self.assertTrue(plan.plan)
        self.assertIsNone(plan.save_results)
        self.assertIsNone(plan.cache)
        for options in (("--save-results", "result"), ("--cache", "cache"),
                        ("--save-results", "result", "--cache", "cache")):
            with self.subTest(options=options):
                args = self.cli(*self.TRY, *options, "--reuse-from", "previous",
                                "--require-build-lock", "checked.lock", "--tcg",
                                "--system", app.arm.TARGET, "--example", "component")
                self.assertTrue(args.build_only)
                self.assertEqual(args.trial, Path("choice.nxsrc"))
                self.assertEqual(args.save_results, Path("result") if "--save-results" in options else None)
                self.assertEqual(args.cache, Path("cache") if "--cache" in options else None)
                self.assertEqual(args.reuse_from, Path("previous"))
                self.assertEqual(args.require_build_lock, Path("checked.lock"))
                self.assertTrue(args.tcg)
                self.assertEqual((args.system, args.example), (app.arm.TARGET, "component"))
        self.assertEqual(self.cli(*self.TRY, "--plan", "--cache", "cache").cache, Path("cache"))

    def test_build_only_requires_try_and_rejects_conflicting_modes(self):
        build = (*self.TRY, "--save-results", "result")
        cases = (("--build-only",), ("--build-only", "--cache", "cache"), self.TRY, (*build, "--plan"),
                 (*build, "--save", "saved.nxsrc"), (*build, "--load", "load.nxsrc"),
                 (*build, "--check"), (*build, "--print-build-lock"),
                 (*build, "--choose", "chosen.nith"), (*build, "--print-options", "on"),
                 (*build, "--results", "existing"))
        for args in cases:
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                self.cli(*args)
            self.assertEqual(error.exception.code, 2)

    def setUp(self):
        self.key = (app.arm.TARGET, "component", "off")
        self.raw = b"reviewed output"
        self.step = SimpleNamespace(node="xxd", filename="xxd-include.nar", store="/nix/store/input-xxd",
                                    expected="sha256:example", size=len(self.raw), verify=Mock())
        self.data = {"build.lock": b"tested lock\n", "options.nith": b"tested options\n"}
        self.build = trial.Trial(self.key, [self.step], self.data, {})

    def test_build_only_plan_counts_build_vms(self):
        for cached, count in (({}, 2), ({"xxd": self.raw}, 0)):
            with self.subTest(count=count):
                self.build.cached = cached
                self.assertEqual(self.build.plan(build_only=True).splitlines()[-1],
                                 f"{count} disposable build VMs, no activation or session")
        self.assertIn("then one temporary UID 1000 session", self.build.plan().splitlines()[-1])

    def run_main(self, *, plan=False, corrupt=False, wrong_lock=False, system=None, example=None):
        with tempfile.TemporaryDirectory() as path, ExitStack() as stack:
            root = Path(path)
            archive, request, lock = (root / name for name in ("source-lab.pyz", "choice.nxsrc", "checked.lock"))
            with zipfile.ZipFile(archive, "w"):
                pass
            project = b"reviewed project\n"
            request.write_bytes(project)
            lock.write_bytes(b"another lock\n" if wrong_lock else self.data["build.lock"])
            rows = {app.results.package(self.key[0], self.step.node): hashlib.sha256(self.raw).hexdigest()}
            locks = {self.key: self.data["build.lock"]}
            args = [str(archive), "--try", str(request), "--build-only", "--tcg",
                    "--require-build-lock", str(lock), "--reuse-from", "previous",
                    "--system", system or self.key[0], "--example", example or self.key[1]]
            args.extend(["--plan"] if plan else ["--save-results", "result", "--cache", "cache"])
            stack.enter_context(patch.object(sys, "argv", args))
            stack.enter_context(patch.object(app, "validate", return_value=(rows, {self.key: project}, locks)))
            cache = stack.enter_context(patch.object(app.source_cache, "Cache")).return_value
            target = stack.enter_context(patch.object(trial.Destination, "open")).return_value
            prepare = stack.enter_context(patch.object(trial, "prepare", return_value=self.build))
            outputs = trial.builder.controls(self.build.steps, self.data)
            outputs[self.step.filename] = b"corrupt output!" if corrupt else self.raw
            reproduce = stack.enter_context(patch.object(trial.builder, "reproduce", return_value=outputs))
            for name in ("load", "command", "watch"):
                stack.enter_context(patch.object(app, name, side_effect=AssertionError(f"guest console called {name}")))
            stdout = stack.enter_context(redirect_stdout(io.StringIO()))
            events = Mock()
            events.attach_mock(self.step.verify, "verify")
            events.attach_mock(cache.store, "store")
            events.attach_mock(target.publish, "publish")
            if system or example:
                error = "different architecture or example"
            elif wrong_lock:
                error = "build lock mismatch"
            elif corrupt:
                error = "checksum mismatch"
            else:
                error = None
            if error:
                with self.assertRaisesRegex(ValueError, error):
                    app.main()
                cache.store.assert_not_called()
                target.publish.assert_not_called()
            else:
                app.main()
                self.assertIn("2 disposable build VMs, no activation or session", stdout.getvalue().splitlines())
            if system or example or wrong_lock:
                prepare.assert_not_called()
            else:
                prepare.assert_called_once()
                self.assertEqual(prepare.call_args.args[1:5], (rows, locks, self.key, Path("previous")))
            if plan or system or example or wrong_lock:
                reproduce.assert_not_called()
                self.assertEqual(events.mock_calls, [])
            else:
                reproduce.assert_called_once()
                self.assertEqual(reproduce.call_args.args[1:], (rows, self.key[0], [self.step], self.data, True))
                if not corrupt:
                    cache.store.assert_called_once_with(self.key, outputs)
                    target.publish.assert_called_once_with(outputs)
                    self.assertEqual(events.mock_calls[0][0], "verify")

    def test_build_only_plans_without_console_or_build(self):
        self.run_main(plan=True)

    def test_build_only_publishes_verified_outputs_without_console(self):
        self.run_main()

    def test_build_only_rejects_corrupt_outputs_without_publication(self):
        self.run_main(corrupt=True)

    def test_build_only_enforces_the_requested_build_lock(self):
        self.run_main(wrong_lock=True)

    def test_build_only_applies_architecture_and_example_filters(self):
        for filters in ({"system": app.X86}, {"example": "variant"}):
            with self.subTest(filters=filters):
                self.run_main(**filters)


if __name__ == "__main__":
    unittest.main()
