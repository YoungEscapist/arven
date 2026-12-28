#!/usr/bin/env python3
"""Check host-only, non-destructive Nith project conversion without Nix or a VM."""
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from tools import personal  # noqa: E402


class Retarget(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="nith transfer ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.source = personal.snapshot(root / "configs/console/system.nith", self.work / "source")
        self.target = self.work / "новая конфигурация"
        self.env = dict(os.environ, HOME=tmp.name, TMPDIR=tmp.name, PATH=str(self.work / "empty"),
                        NIXITH_CATALOGS=str(self.work / "no-extra-index"))
        for var in ("NIT_INDEX", "NIT_SIGNATURE", "NIT_PUBKEY"):
            self.env.pop(var, None)
        for key in ("NIT_TREE", "NINIT_TREE", "NITH", "NITH_HOST", "NIT"):
            if key in self.env:
                self.env[key] = str(Path(self.env[key]).absolute())

    def convert(self, *, source=None, target=None, system="aarch64-linux", error=False):
        source = source or self.source
        target = target or self.target
        before = set(self.work.iterdir())
        result = sp.run([sys.executable, root / "nixith-vm", "retarget", source.relative_to(self.work),
                         target.name, "--no-nix", "--system", system], cwd=self.work, env=self.env,
                        capture_output=True, timeout=30)
        self.assertNotIn(b"Traceback", result.stderr)
        if error:
            self.assertGreater(result.returncode, 0)
            self.assertEqual(set(self.work.iterdir()), before)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.decode().strip(), str(target / "system.nith"))
        self.assertEqual(set(self.work.iterdir()), before | {target})
        return target / "system.nith"

    @staticmethod
    def files(directory):
        return {p.relative_to(directory): p.read_bytes() for p in directory.rglob("*") if p.is_file()}

    def test_round_trip_preserves_comments_optional_and_crlf(self):
        comment = '# Пример packages "catalog.lock" "x86_64-linux" [fd]\r\n'
        text = self.source.read_text().replace("[ripgrep]", "[ripgrep] optional [jq, hello]")
        text = text.replace('hostname = "nixith"', 'hostname = "aarch64-linux"')
        initial = (comment + text.rstrip().replace("\n", "\r\n")).encode()
        self.source.write_bytes(initial)
        (self.source.parent / "etc/motd").write_bytes(b"personal motd\n")
        original = self.files(self.source.parent)
        arm = self.convert()
        expected = initial.replace(b'"x86_64-linux" [ripgrep]', b'"aarch64-linux" [ripgrep]')
        self.assertEqual(arm.read_bytes(), expected)
        lock = (arm.parent / "catalog.lock").read_text().splitlines()
        self.assertEqual(lock[0].split("\t")[3], "aarch64-linux")
        self.assertEqual([row.split("\t")[0] for row in lock[1:]], ["hello", "jq", "ripgrep"])
        back = self.convert(source=arm, target=self.work / "back", system="x86_64-linux")
        self.assertEqual(self.files(back.parent), original)
        self.assertEqual(self.files(self.source.parent), original)

    def test_copy_only_project_inputs(self):
        expected = self.files(self.source.parent)
        (self.source.parent / "notes").write_bytes(b"private")
        (self.source.parent / "etc/private").write_bytes(b"private")
        self.convert(system="x86_64-linux")
        self.assertEqual(self.files(self.target), expected)
        for file in (self.target, *self.target.rglob("*")):
            self.assertEqual(stat.S_IMODE(file.lstat().st_mode), 0o700 if file.is_dir() else 0o600)

    def test_refuse_existing_paths_and_bad_system(self):
        self.convert(system="unsupported-linux", error=True)
        self.target.mkdir()
        original = self.target.lstat().st_ino
        self.convert(error=True)
        self.assertEqual(original, self.target.lstat().st_ino)
        self.assertFalse(list(self.target.iterdir()))
        self.target.rmdir()
        self.target.symlink_to(self.work / "absent")
        self.convert(error=True)
        self.assertTrue(self.target.is_symlink())
        self.assertFalse((self.work / "absent").exists())

    def test_invalid_project_cannot_produce_a_valid_copy(self):
        original = self.source.read_bytes()
        for bad in (original + b'\nimport "extra.nith"',
                    original.replace(b"catalog.lock", b"elsewhere.lock"),
                    original.replace(b"[ripgrep]", b"[ripgrep] optional [unknown]"),
                    original.replace(b"requires = [console]", b"requires = [missing]")):
            with self.subTest(bad=bad[-60:]):
                self.source.write_bytes(bad)
                self.convert(error=True)
                self.assertEqual(self.source.read_bytes(), bad)
        self.source.write_bytes(original)
        shutil.copyfile(root / "configs/arm64/catalog.lock", self.source.parent / "catalog.lock")
        self.convert(error=True)
        self.assertFalse(self.target.exists())

    def test_no_symlinks_or_fifo(self):
        for name in ("etc/passwd", "catalog.lock", "system.nith"):
            path = self.source.parent / name
            original = path.with_suffix(".original")
            path.rename(original)
            path.symlink_to(original)
            self.convert(error=True)
            path.unlink()
            os.mkfifo(path)
            self.convert(error=True)
            path.unlink()
            original.rename(path)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("use a regular user")
    unittest.main()
