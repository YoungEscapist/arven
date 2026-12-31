#!/usr/bin/env python3
"""Exercise offline Nith planning with two real personal archives, never executing either one."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import unittest
import zipfile

from home_wire import record, snapshot

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from tools import home_store, local_index  # noqa: E402


class ProfilePlanCLI(unittest.TestCase):
    archive = root / "build/nixith-7.4.pyz"
    previous = root / "build/nixith-profile-7.4-r2.pyz"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Nith personal plan ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.store = self.work / "сохранения"
        self.config = self.work / "мой профиль.nith"
        self.report = b"# PRIVATE_COMMENT\r\n" + (root / "configs/user/report.nith").read_bytes()
        self.tools = (root / "configs/user/tools.nith").read_bytes()
        self.config.write_bytes(self.report)
        self.config.chmod(0o600)
        (self.work / "catalog.lock").write_text("UNTRUSTED_NEIGHBOUR")

        # Only pass a private copy of the signed catalogue matching the larger
        # bundle. Even the test exercising the older bundle sees file and which.
        with zipfile.ZipFile(self.archive) as source, source.open("x86_64-linux/nit.lock") as lock:
            key = lock.readline(512).decode("ascii").split("\t")[4].removeprefix("sha256:")
        self.assertRegex(key, r"^[01][0-9abcdfghijklmnpqrsvwxyz]{51}$")
        registry = self.work / "registry"
        registry.mkdir(mode=0o700)
        files = local_index.inputs(local_index.registry(root) / key, key)
        self.catalogue = registry / key
        self.catalogue.mkdir(mode=0o700)
        for name, path in files.items():
            shutil.copyfile(path, self.catalogue / name)
            (self.catalogue / name).chmod(0o600)

        # Detect forbidden commands even if the caller ignores their failure.
        tools = self.work / "bin"
        tools.mkdir()
        guard = tools / "unexpected"
        guard.write_text('#!/bin/sh\n: > "$HOME/forbidden"\nexit 99\n')
        guard.chmod(0o700)
        for name in ("nix", "nix-store", "qemu-system-x86_64", "qemu-system-aarch64"):
            (tools / name).symlink_to(guard)
        host = Path(os.environ.get("NITH_PROFILE_HOST", root / "build/nith-profile-host")).absolute()
        self.env = dict(HOME=str(self.work), TMPDIR=str(self.work), PATH=str(tools), PYTHONDONTWRITEBYTECODE="1",
                        QEMU=str(guard), QEMU_AARCH64=str(guard), NITH_PROFILE_HOST=str(host),
                        NIXITH_CATALOGS=str(registry))
        for name in ("NIT", "NIT_TREE", "NINIT_TREE"):
            if name in os.environ:
                self.env[name] = str(Path(os.environ[name]).absolute())

    def contents(self):
        paths = [self.archive, self.previous, *self.work.rglob("*")]
        return {p: (p.lstat().st_ino, p.lstat().st_ctime_ns) for p in paths}

    def plan(self, *args, archive=None, status=0):
        before = self.contents()
        cli = [sys.executable, "-B", root / "nixith-vm", "--state", self.work / "state", "requests",
               "--archive", archive or self.archive, *args]
        result = sp.run(cli, cwd=self.work, env=self.env, stdin=sp.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(self.contents(), before)
        for private in ("Traceback", "PRIVATE_COMMENT", "PRIVATE_ARGUMENT", "UNTRUSTED_NEIGHBOUR", "PRIVATE_SAVED"):
            self.assertNotIn(private, result.stdout + result.stderr)
        self.assertEqual(result.returncode, status, (args, result.stderr, result.stdout))
        if status:
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr)
        return result

    def check_plan(self, output, *steps):
        rows = [line.strip() for line in output.splitlines() if line.strip()]
        first, second = local_index.TARGETS
        self.assertEqual([row for row in rows if row in local_index.TARGETS], [first, second])
        split = rows.index(second)
        self.assertEqual(rows[rows.index(first) + 1:split], list(steps), first)
        self.assertEqual(rows[split + 1:], list(steps), second)

    def check_report(self, output, *changes):
        # The existing worker stays up. Only boot needs to acquire a new dependency.
        self.check_plan(output, *changes, "stop boot", "rescan", "start report", "start boot")

    def test_unchanged_profile_and_service_only_restart(self):
        default = (root / "configs/user/profile.nith").read_bytes()
        self.config.write_bytes(default)
        self.check_plan(self.plan("--config", self.config).stdout, "No changes")
        self.config.write_bytes(default.replace(b'"86400"', b'"43200"'))
        self.check_plan(self.plan("--config", self.config).stdout,
                        "stop boot", "stop worker", "rescan", "start worker", "start boot")

    def test_native_service_and_package_plan_in_both_formats(self):
        for path in (self.archive, self.previous):
            with self.subTest(path=path):
                result = self.plan("--config", self.config, archive=path)
                self.check_report(result.stdout, "+ jq 1.8.2")

    def test_archive_selection_overrides_other_available_catalogues(self):
        self.config.write_bytes(self.tools)
        self.check_report(self.plan("--config", self.config, "--no-nix").stdout, "+ file 5.48", "+ which 2.25")
        result = self.plan("--config", self.config, archive=self.previous, status=1)
        for name in ("file", "which"):
            self.assertIn(f"{name} (required)", result.stderr)
        self.config.write_bytes(self.report.replace(b"[fd, tree]", b"[fd, tree, which]"))
        result = self.plan("--config", self.config, archive=self.previous, status=1)
        self.assertIn("which (optional)", result.stderr)

    def test_saved_generations_are_read_only_and_distinct(self):
        with home_store.Store(self.store) as store:
            for draft in (self.report, self.tools):
                store.publish(snapshot(record(b"catalog.lock", b"UNTRUSTED_NEIGHBOUR"),
                                       record(b"profile.nith", draft), record(b"secret", b"PRIVATE_SAVED")))
        old = self.plan("--home", self.store, "--restore", "1")
        latest = self.plan("--home", self.store)
        self.assertIn("--restore 1", old.stderr)
        self.assertIn("--restore 2", latest.stderr)
        self.assertEqual(old.stdout, self.plan("--config", self.config).stdout)
        self.check_report(latest.stdout, "+ file 5.48", "+ which 2.25")
        self.plan("--home", self.store, "--restore", "3", status=2)

    def test_service_is_planned_without_running_or_printing_its_arguments(self):
        self.config.write_bytes(self.report.replace(b'"pkg:jq/jq", "-n", "6 * 7"',
                                                    b'"/bin/sh", "-c", "echo PRIVATE_ARGUMENT > forbidden"'))
        result = self.plan("--config", self.config)
        self.check_report(result.stdout, "+ jq 1.8.2")
        self.assertFalse((self.work / "forbidden").exists())

    def test_program_must_exist_in_the_exact_guest_for_both_phases(self):
        for command in (b"pkg:jq/no-such-program", b"/bin/absent", b"/bin", b"/etc/passwd"):
            with self.subTest(command=command):
                self.config.write_bytes(self.report.replace(b"pkg:jq/jq", command))
                result = self.plan("--config", self.config, status=2)
                self.assertIn("report exec", result.stderr)
                self.assertNotIn("6 * 7", result.stderr)
        self.config.write_bytes(self.report + b'\nservice idle { type = oneshot exec = ["/bin/sh"] '
                                b'stop_exec = ["pkg:jq/gone", "PRIVATE_ARGUMENT"] }\n')
        self.assertIn("idle stop_exec", self.plan("--config", self.config, status=2).stderr)

    def test_program_in_runtime_directory_is_explicitly_deferred(self):
        self.config.write_bytes(self.report.replace(b"pkg:jq/jq", b"/home/demo/PRIVATE_ARGUMENT"))
        result = self.plan("--config", self.config)
        self.assertEqual(result.stdout.count("Check in the guest: report exec"), 2)

    def test_invalid_service_or_catalogue_never_prints_a_partial_plan(self):
        self.config.write_bytes(self.report.replace(b"[worker, report]", b"[worker, report, absent]"))
        self.plan("--config", self.config, status=2)
        self.config.write_bytes(self.report)
        (self.catalogue / "index.sig").write_bytes(bytes(64))
        self.plan("--config", self.config, status=2)

    def test_reject_conflicting_inputs_and_bad_archives(self):
        for args in ([], ["--home", self.store], ["--config", self.config, "--home", self.store],
                     ["--config", self.config, "--restore", "1"], ["--home", self.store, "--restore", "0"],
                     ["--config", self.config, "--cache"], ["--config", self.config, "--fetch"]):
            with self.subTest(args=args):
                self.plan(*args, status=2)
        path = self.work / "bad.pyz"
        path.symlink_to(self.archive)
        self.plan("--config", self.config, archive=path, status=2)
        path.unlink()
        path.write_bytes(b"not a personal archive")
        self.plan("--config", self.config, archive=path, status=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--archive", type=Path, default=ProfilePlanCLI.archive, help="v2 with file and which")
    parser.add_argument("--previous", type=Path, default=ProfilePlanCLI.previous, help="v1 with the basic five programs")
    args, remaining = parser.parse_known_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    ProfilePlanCLI.archive = args.archive.absolute()
    ProfilePlanCLI.previous = args.previous.absolute()
    unittest.main(argv=[sys.argv[0], *remaining])
