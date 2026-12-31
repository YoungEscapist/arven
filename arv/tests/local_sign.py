#!/usr/bin/env python3
"""Offline integration of the standalone publisher with the stock nit CLI."""
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess as sp
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SIGN = ROOT / "target/local-sign"
NIT = ROOT / "target/release/nit"
SAMPLE = ROOT / "catalog/small.tsv"


def short_writes():
    # Fail the first write in the publisher without filling the filesystem.
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (64, 64))


class LocalSigner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.source = self.work / "вход 1.tsv"
        self.source.write_bytes(SAMPLE.read_bytes())
        self.out = self.work / "new"

    def cli(self, *args, reject=False, **kwargs):
        result = sp.run(args, cwd=self.work, capture_output=True, timeout=5, **kwargs)
        if reject:
            self.assertEqual(result.returncode, 2, result)
            self.assertEqual(result.stdout, b"")
            self.assertTrue(result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(result.stderr, b"")
        return result.stdout

    def sign(self, path):
        self.assertEqual(self.cli(SIGN, self.source.name, path.name, umask=0), b"")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        files = {f.name: f.read_bytes() for f in path.iterdir()}
        self.assertEqual(set(files), {"index.tsv", "index.sig", "index.pub"})
        for f in path.iterdir():
            self.assertTrue(stat.S_ISREG(f.lstat().st_mode))
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual(files["index.tsv"], self.source.read_bytes())
        self.assertEqual(len(files["index.pub"]), 32)
        self.assertEqual(len(files["index.sig"]), 64)
        return files

    def test_new_key_and_existing_reader(self):
        first = self.sign(self.out)
        second = self.sign(self.work / "другой индекс")
        for field in ("index.pub", "index.sig"):
            self.assertNotEqual(first[field], second[field])
        self.assertEqual(self.cli(NIT, "systems", "--config", self.out),
                         b"aarch64-linux\t6\nx86_64-linux\t6\n")
        for platform in ("x86_64-linux", "aarch64-linux"):
            expected = self.cli(NIT, "lock", "--index", SAMPLE,
                                "--key", ROOT / "tests/fixtures/demo.pub",
                                "--signature", ROOT / "tests/fixtures/demo.sig",
                                "--system", platform, "hello", "ripgrep")
            actual = self.cli(NIT, "lock", "--index", self.out / "index.tsv",
                              "--key", self.out / "index.pub", "--signature", self.out / "index.sig",
                              "--system", platform, "hello", "ripgrep")
            self.assertEqual(actual, expected)
        # Verification covers the complete original byte sequence, not just
        # the requested platform or the subset selected by the lock.
        for name, old in first.items():
            dest = self.out / name
            new = (old.replace(b"tree\t2.3.2", b"tree\t2.3.3", 1)
                   if name == "index.tsv" else second[name])
            self.assertNotEqual(old, new)
            dest.write_bytes(new)
            self.cli(NIT, "show", "--config", self.out, "--system", "x86_64-linux", "hello",
                     reject=True)
            dest.write_bytes(old)

    def test_usage_does_not_create_output(self):
        for args in ((), (self.source,), (self.source, self.out, "extra")):
            self.cli(SIGN, *args, reject=True)
        self.assertEqual(list(self.work.iterdir()), [self.source])

    def test_refuse_existing_output(self):
        self.out.mkdir()
        self.cli(SIGN, self.source, self.out, reject=True)
        self.assertEqual(list(self.out.iterdir()), [])
        self.out.rmdir()
        expected = self.sign(self.out)
        self.cli(SIGN, self.source, self.out, reject=True)
        self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir()}, expected)
        self.cli(SIGN, self.source, self.source, reject=True)
        self.assertEqual(self.source.read_bytes(), SAMPLE.read_bytes())
        self.assertEqual(set(self.work.iterdir()), {self.source, self.out})

    def test_refuse_symlink_components_and_special_files(self):
        real = self.work / "real"
        real.mkdir()
        (real / "in.tsv").write_bytes(self.source.read_bytes())
        link = self.work / "alias"
        link.symlink_to(real)
        symlink = self.work / "symlink"
        symlink.symlink_to(self.source)
        dangling = self.work / "broken"
        dangling.symlink_to(self.out)
        fifo = self.work / "fifo"
        os.mkfifo(fifo)
        for source in (real, symlink, link / "in.tsv", dangling, fifo):
            with self.subTest(source=source):
                self.cli(SIGN, source, self.out, reject=True)
                self.assertFalse(self.out.exists())
        for new in (link, dangling, link / "new"):
            self.cli(SIGN, self.source, new, reject=True)
        self.assertTrue(link.is_symlink() and dangling.is_symlink())
        self.assertFalse(self.out.exists() or (real / "new").exists())

    def test_no_output_on_malformed_input(self):
        original = self.source.read_bytes()
        for bad in (b"", b"\xff", original.rstrip(), original + b"\n",
                    original.replace(b"\t12\n", b"\t11\n", 1),
                    original.replace(b"tree\t", b"hello\t", 1),
                    original.replace(b"x86_64-linux", b"unknown", 1),
                    b"x" * (1024 * 1024 + 1)):
            self.source.write_bytes(bad)
            self.cli(SIGN, self.source, self.out, reject=True)
            self.assertEqual(list(self.work.iterdir()), [self.source])

    def test_no_partial_output_after_write_failure(self):
        self.cli(SIGN, self.source, self.out, reject=True, preexec_fn=short_writes)
        self.assertEqual(list(self.work.iterdir()), [self.source])

    def test_competing_publishers(self):
        children = [sp.Popen([SIGN, self.source, self.out], cwd=self.work,
                             stdout=sp.PIPE, stderr=sp.PIPE) for _ in range(5)]
        for child in children:
            out, _ = child.communicate(timeout=5)
            self.assertEqual(out, b"")
        self.assertEqual(sorted(child.returncode for child in children), [0, 2, 2, 2, 2])
        self.assertEqual(set(self.work.iterdir()), {self.source, self.out})
        self.assertEqual(self.cli(NIT, "systems", "--config", self.out),
                         b"aarch64-linux\t6\nx86_64-linux\t6\n")


if __name__ == "__main__":
    unittest.main()
