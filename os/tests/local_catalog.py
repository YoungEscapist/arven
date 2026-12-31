#!/usr/bin/env python3
"""Check host-controlled catalogue selection and transactional lock changes without a network or guest."""
import fcntl
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch


root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import image  # noqa: E402
import local_index  # noqa: E402
import personal  # noqa: E402

vm = root / "nixith-vm"
builtin = root / "configs/console/catalog.lock"


class Catalog(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.registry = self.work / "trusted"
        self.env = {**os.environ, "NIXITH_CATALOGS": str(self.registry), "TMPDIR": str(self.work)}
        for parameter in local_index.OVERRIDES:
            self.env.pop(parameter, None)
        self.project = self.work / "личный проект"
        self.entry = self.project / "system.nith"
        self.lock = self.project / "catalog.lock"

    def cli(self, *args, error=None, env=None):
        result = sp.run([vm, *args], env=env or self.env, cwd=self.work, timeout=180, capture_output=True)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, args)
            self.assertFalse(result.stdout, result.stdout)
            self.assertNotIn(b"Traceback", result.stderr)
            self.assertIn(error.encode(), result.stderr)
        return result.stdout.decode()

    def init(self, *requested):
        param = ("--packages", *requested) if requested else ()
        self.assertEqual(self.cli("init", self.project, *param).strip(), str(self.entry))
        return self.entry.read_text()

    def test_arm_personal_uses_the_declared_platform(self):
        self.cli("init", self.project, "--system", "aarch64-linux", "--packages", "hello")
        self.assertIn('"aarch64-linux" [ripgrep, hello]', self.entry.read_text())
        self.assertEqual(self.lock.read_bytes(), (root / "configs/arm64/catalog.lock").read_bytes())
        self.assertEqual(self.cli("packages", self.entry), "hello\t2.12.3\tboot\nripgrep\t15.2.0\tboot\n")
        self.lock.unlink()
        self.assertIn("Updated", self.cli("lock", self.entry))
        self.assertIn("Unchanged", self.cli("lock", self.entry))
        self.assertFalse(self.registry.exists())
        original = self.lock.read_bytes()
        src = self.entry.read_text()
        self.entry.write_text(src.replace("aarch64-linux", "unrecognised"))
        self.cli("lock", self.entry, error="expected catalog.lock")
        self.assertEqual(self.lock.read_bytes(), original)
        self.entry.write_text(src.replace("aarch64-linux", "x86_64-linux"))
        self.cli("packages", self.entry, error="platform mismatch")
        self.assertIn("Updated", self.cli("lock", self.entry))
        self.assertEqual(self.lock.read_bytes(), builtin.read_bytes())
        self.cli("lock", root / "configs/arm64/system.nith", error="personal project")

    def test_arm_optional_uses_signed_common_index(self):
        self.cli("init", self.project, "--system", "aarch64-linux", "--optional", "jq", "hello")
        self.assertIn("[ripgrep] optional [hello, jq]", self.entry.read_text())
        self.assertIn("jq\t1.8.2\toptional", self.cli("packages", self.entry))
        self.assertIn(b"wdbb5sdyjpwhyq5bli57vhywn1rd67zx-jq", self.lock.read_bytes())
        self.assertFalse(self.registry.exists())
        for cmd, flags in (([root / "preview", "system"], ["--config", self.entry, "--check"]),
                           ([root / "preview", "arm64"], ["--config", builtin.parent / "system.nith", "--check"])):
            result = sp.run([*cmd, *flags], cwd=self.work, env=self.env, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"in the project", result.stderr)

    def test_arm_extended_index_and_reuse(self):
        self.cli("init", self.project, "--system", "aarch64-linux", "--optional", "which", "file")
        self.assertIn("which\t2.25\toptional", self.cli("packages", self.entry))
        previous = self.lock.read_bytes()
        self.assertIn(b"\taarch64-linux\t", previous)
        self.assertEqual(previous.count(b"\n"), 5)
        self.assertEqual(len(list(self.registry.iterdir())), 1)
        self.assertIn("Unchanged", self.cli("lock", self.entry))
        self.assertEqual(previous, self.lock.read_bytes())

    def test_digest_and_preinstalled_selection(self):
        self.assertEqual(local_index.digest((image.nit / "catalog/small.tsv").read_bytes()),
                         local_index.lock_id(builtin))
        initial = self.init("tree", "hello", "ripgrep")
        self.assertIn("[ripgrep, hello, tree]", initial)
        self.assertEqual(self.lock.read_bytes(), builtin.read_bytes())
        self.assertFalse(self.registry.exists())
        self.assertIn("hello\t2.12.3\tboot\n", self.cli("packages", self.entry))
        self.assertIn("Unchanged", self.cli("lock", self.entry))
        self.lock.unlink()
        self.assertIn("Updated", self.cli("lock", self.entry))
        self.assertEqual(self.lock.read_bytes(), builtin.read_bytes())

    def test_optional_selection_is_pinned_but_not_installed_at_boot(self):
        for args in (["--optional", "ripgrep"], ["--packages", "hello", "--optional", "hello"],
                     ["--optional", "tree", "tree"], ["--optional", "busybox"]):
            self.cli("init", self.project, *args, error="")
            self.assertFalse(self.project.exists())
        self.cli("init", self.project, "--packages", "hello", "--optional", "which", "file")
        text = self.entry.read_text()
        self.assertIn("[ripgrep, hello] optional [file, which]", text)
        self.assertIn("file\t5.48\toptional", self.cli("packages", self.entry))
        self.assertIn("which\t2.25\toptional", self.cli("packages", self.entry))
        before = self.lock.stat()
        self.entry.write_text(text.replace("hello] optional [file, which]", "hello, file] optional [which]"))
        self.assertIn("Unchanged", self.cli("lock", self.entry))
        self.assertEqual(self.lock.stat().st_ino, before.st_ino)
        self.assertIn("file\t5.48\tboot", self.cli("packages", self.entry))

    def test_builtin_optional_must_be_installable(self):
        initial = self.init()
        self.entry.write_text(initial.replace("[ripgrep]", "[ripgrep] optional [busybox]"))
        self.cli("packages", self.entry, error="offline medium")
        self.cli("lock", self.entry, error="busybox is already")

    def test_only_explicit_nixpkgs_names(self):
        for names in (["hello", "hello"], ["../other"], ["raw.name"], ["x;echo"], ["_bad"],
                      ["a" * 129], ["busybox"], [f"name{n}" for n in range(124)]):
            with self.subTest(request=names):
                self.cli("init", self.project, "--packages", *names, error="")
                self.assertFalse(self.project.exists())
        self.assertFalse(self.registry.exists())
        self.cli("lock", builtin.parent / "system.nith", error="personal project")

    def test_old_lock_preserved_after_bad_request(self):
        initial = self.init()
        old = self.lock.read_bytes()
        for changed in (initial.replace("ripgrep]", "ripgrep, hello, hello]"),
                        initial.replace('"/bin/console"', '"/bin/off"'),
                        initial + "\ntarget boot {}\n", initial + '\nimport "missing.nith"\n',
                        initial.replace('"catalog.lock"', '"sibling.lock"')):
            self.entry.write_text(changed)
            self.cli("lock", self.entry, error="")
            self.assertEqual(self.lock.read_bytes(), old)
            self.assertEqual(self.entry.read_text(), changed)
        self.entry.write_text(initial)
        self.lock.write_text("unrelated content")
        self.cli("lock", self.entry, error="invalid lock")
        self.assertEqual(self.lock.read_text(), "unrelated content")

    def test_serialization_and_links(self):
        self.init()
        with personal.directory(self.project) as fd:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.cli("lock", self.entry, error="another project change")
        saved = self.lock.rename(self.work / "actual")
        self.lock.symlink_to(saved)
        self.cli("lock", self.entry, error="")
        self.assertTrue(self.lock.is_symlink())
        self.assertEqual(saved.read_bytes(), builtin.read_bytes())
        self.lock.unlink()
        saved.rename(self.lock)
        self.project.chmod(0o777)
        self.cli("lock", self.entry, error="owned project")

    def test_detect_changed_snapshot_and_no_partial_publication(self):
        initial = self.init()
        old = self.lock.read_bytes()
        stage = self.work / "snapshot"
        personal.snapshot(self.entry, stage)
        with personal.directory(self.project) as fd:
            for file in (self.entry, self.lock, self.project / "etc/hosts"):
                original = file.read_bytes()
                file.write_bytes(original + b"edited\n")
                with self.assertRaisesRegex(ValueError, "changed"):
                    personal.replace_lock(fd, self.entry, stage, old, b"new")
                self.assertEqual(file.read_bytes(), original + b"edited\n")
                file.write_bytes(original)
            with patch.object(os, "replace", side_effect=OSError("interrupted")):
                with self.assertRaisesRegex(OSError, "interrupted"):
                    personal.replace_lock(fd, self.entry, stage, old, b"new")
        self.assertEqual(self.entry.read_text(), initial)
        self.assertEqual(self.lock.read_bytes(), old)
        self.assertFalse(list(self.project.glob(".catalog-*")))

    def test_unchanged_result_still_checks_the_snapshot(self):
        initial = self.init()
        old = self.lock.read_bytes()
        with patch.object(image, "check_personal",
                          side_effect=lambda *a, **k: self.entry.write_text(initial + "# editor changed it\n")):
            with self.assertRaisesRegex(ValueError, "changed"):
                personal.relock(self.entry, image, local_index)
        self.assertEqual(self.lock.read_bytes(), old)
        self.entry.write_text(initial)
        with patch.object(image, "check_personal", side_effect=lambda *a, **k: self.lock.unlink()):
            with self.assertRaisesRegex(ValueError, "changed"):
                personal.relock(self.entry, image, local_index)
        self.assertFalse(self.lock.exists())
        self.assertFalse(list(self.project.glob(".catalog-*")))

    def test_sync_failures_are_reported_on_the_correct_side_of_publication(self):
        self.init()
        old = self.lock.read_bytes()
        stage = self.work / "snapshot"
        personal.snapshot(self.entry, stage)
        with personal.directory(self.project) as fd:
            with patch.object(os, "fsync", side_effect=OSError("file sync")):
                with self.assertRaisesRegex(OSError, "file sync"):
                    personal.replace_lock(fd, self.entry, stage, old, b"new")
                self.assertEqual(self.lock.read_bytes(), old)
            with patch.object(os, "fsync", side_effect=[None, OSError("directory sync")]):
                with self.assertRaisesRegex(OSError, "published but durability is unconfirmed"):
                    personal.replace_lock(fd, self.entry, stage, old, b"new")
                self.assertEqual(self.lock.read_bytes(), b"new")
        self.assertFalse(list(self.project.glob(".catalog-*")))

    def test_new_lock_never_replaces_a_concurrent_creator(self):
        self.init()
        self.lock.unlink()
        stage = self.work / "snapshot"
        personal.snapshot(self.entry, stage, allow_missing_lock=True)
        real_link = os.link

        def competitor(*args, **kwargs):
            self.lock.write_bytes(b"other")
            return real_link(*args, **kwargs)

        with personal.directory(self.project) as fd, patch.object(os, "link", side_effect=competitor):
            with self.assertRaises(FileExistsError):
                personal.replace_lock(fd, self.entry, stage, None, b"new")
        self.assertEqual(self.lock.read_bytes(), b"other")
        self.assertFalse(list(self.project.glob(".catalog-*")))

    def test_registry_sync_precedes_project_lock(self):
        initial = self.init()
        old = self.lock.read_bytes()
        self.entry.write_text(initial.replace("[ripgrep]", "[ripgrep, file]"))
        with patch.dict(os.environ, self.env, clear=True), patch.object(
                local_index, "sync_registry", side_effect=OSError("registry sync")):
            with self.assertRaisesRegex(OSError, "registry sync"):
                personal.relock(self.entry, image, local_index)
        self.assertEqual(self.lock.read_bytes(), old)
        self.assertFalse(list(self.project.glob(".catalog-*")))
        self.assertIn("Updated", self.cli("lock", self.entry))
        self.assertIn("file\t5.48\tboot", self.cli("packages", self.entry))

    def test_extended_pool_is_bound_to_trusted_directory(self):
        initial = self.init()
        new = initial.replace("[ripgrep]", "[ripgrep, which, file]")
        self.entry.write_text(new)
        self.cli("packages", self.entry, error="absent from lock")
        self.assertIn("Updated", self.cli("lock", self.entry))
        self.assertEqual(self.entry.read_text(), new)
        self.assertEqual(stat.S_IMODE(self.lock.stat().st_mode), 0o600)
        content = self.lock.read_bytes()
        saved = self.registry / local_index.lock_id(self.lock)
        self.assertEqual({p.name for p in saved.iterdir()}, set(local_index.FILES))
        identity = {p.name: (p.stat().st_ino, p.read_bytes()) for p in saved.iterdir()}
        self.assertIn("file\t5.48\tboot\n", self.cli("packages", self.entry))
        explicit = {**self.env, "NIXITH_CATALOGS": str(self.work / "absent"),
                    "NIT_INDEX": str(saved / "index.tsv"), "NIT_PUBKEY": str(saved / "index.pub"),
                    "NIT_SIGNATURE": str(saved / "index.sig")}
        self.assertIn("file\t5.48\tboot\n", self.cli("packages", self.entry, env=explicit))
        # A second lock of an unchanged project must not require Nix, even on PATH.
        commands = self.work / "commands"
        commands.mkdir()
        (commands / "python3").symlink_to(sys.executable)
        before = self.lock.stat()
        self.assertIn("Unchanged", self.cli("lock", self.entry, env={**self.env, "PATH": str(commands)}))
        self.assertEqual(self.lock.stat().st_ino, before.st_ino)
        other = self.work / "other"
        self.cli("init", other, "--packages", "file", "which")
        self.assertEqual((other / "catalog.lock").read_bytes(), content)
        self.assertEqual({p.name: (p.stat().st_ino, p.read_bytes()) for p in saved.iterdir()}, identity)
        # A signature adjacent to a project must never become its trust anchor.
        for filename in local_index.FILES:
            shutil.copyfile(saved / filename, self.project / filename)
        elsewhere = saved.rename(self.work / "elsewhere")
        self.cli("packages", self.entry, error="missing local catalogue")
        elsewhere.rename(saved)
        saved.chmod(0o755)
        self.cli("packages", self.entry, error="private")
        saved.chmod(0o700)
        for file in local_index.FILES:
            p = saved / file
            data = p.read_bytes()
            p.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            self.cli("packages", self.entry, error="")
            self.assertEqual(self.lock.read_bytes(), content)
            p.write_bytes(data)
        key = saved / "index.pub"
        key.unlink()
        key.symlink_to(self.project / "index.pub")
        self.cli("packages", self.entry, error="invalid local catalogue file")
        key.unlink()
        key.write_bytes(identity["index.pub"][1])
        self.entry.write_text(initial)
        self.assertIn("Updated", self.cli("lock", self.entry))
        self.assertEqual(self.lock.read_bytes(), builtin.read_bytes())


if __name__ == "__main__":
    if not os.getuid():
        raise SystemExit("use a regular user")
    unittest.main()
