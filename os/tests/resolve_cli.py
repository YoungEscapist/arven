#!/usr/bin/env python3
"""Check exact package resolution with no evaluator, registry contents or network inputs."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest


root = Path(__file__).resolve().parents[1]
x86, arm = "x86_64-linux", "aarch64-linux"


class Resolve(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="nixith resolve ")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.registry = self.work / "registry"
        self.registry.mkdir(mode=0o700)
        self.env = dict(PATH="", HOME=str(self.work), TMPDIR=str(self.work), PYTHONDONTWRITEBYTECODE="1",
                        NIXITH_CATALOGS=str(self.registry))
        for key in ("NIT", "NIT_TREE"):
            if key in os.environ:
                self.env[key] = str(Path(os.environ[key]).absolute())
        self.tree = Path(self.env.get("NIT_TREE", root.parent / "nit-next"))
        self.sample = self.tree / "catalog/small.tsv"
        self.signed = {}
        for record in self.sample.read_text().splitlines()[1:]:
            platform, name, version, path = record.split("\t")
            self.signed[name, platform] = f"{name}\t{version}\t{platform}\tsigned\t{path}"

    def resolve(self, *args, status=0):
        def snapshot():
            return {p.relative_to(self.work): (p.lstat().st_ino, p.lstat().st_ctime_ns)
                    for p in self.work.rglob("*")}

        cmd = [sys.executable, root / "nixith-vm", "--state", self.work / "state", "resolve", *args]
        before = snapshot()
        result = sp.run(cmd, env=self.env, cwd=self.work, stdin=sp.DEVNULL,
                        text=True, capture_output=True, timeout=30)
        self.assertEqual(snapshot(), before, args)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, status, (args, result.stderr))
        if status == 2:
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr)
        return result.stdout.splitlines()

    def test_signed_inputs_need_no_evaluator(self):
        names = ("ripgrep", "hello")
        both = [self.signed[name, target] for name in names for target in (x86, arm)]
        self.assertEqual(self.resolve(*names), both)
        self.assertEqual(self.resolve("--no-nix", *names), both)
        for target in (x86, arm):
            with self.subTest(target=target):
                self.assertEqual(self.resolve("--system", target, *names),
                                 [self.signed[name, target] for name in names])

    def test_unknown_and_bootstrap_preserve_signed_rows(self):
        actual = self.resolve("--no-nix", "hello", "vim", "busybox", "ripgrep", status=1)
        self.assertEqual(actual, [
            self.signed["hello", x86], self.signed["hello", arm],
            f"vim\t-\t{x86}\tunknown\t-", f"vim\t-\t{arm}\tunknown\t-",
            f"busybox\t-\t{x86}\tbootstrap\t-", f"busybox\t-\t{arm}\tbootstrap\t-",
            self.signed["ripgrep", x86], self.signed["ripgrep", arm],
        ])
        self.assertEqual(self.resolve("--system", arm, "--no-nix", "busybox", status=1),
                         [f"busybox\t-\t{arm}\tbootstrap\t-"])

    def test_maximum_batch_and_name_length(self):
        names = ["9" + "x" * 127, *(f"pkg_test-{i}" for i in range(15))]
        actual = self.resolve("--no-nix", *names, status=1)
        self.assertEqual(actual, [f"{name}\t-\t{target}\tunknown\t-"
                                  for name in names for target in (x86, arm)])
        self.resolve("--no-nix", *names, "extra", status=2)

    def test_bad_arguments_never_print_partial_rows(self):
        for args in ((), ("--system", "unknown", "hello"), ("hello", "ripgrep", "hello")):
            with self.subTest(args=args):
                self.resolve("--no-nix", *args, status=2)
        for name in ("", "a" * 129, "_name", "-name", "a.b", "x/y", "a b", "a\tb", "abc\n", "чай"):
            with self.subTest(name=name):
                self.resolve("--no-nix", "hello", name, status=2)

    def test_cache_distinguishes_missing_files_and_unknown_names(self):
        self.env.update(METADATA=str(self.tree / "tests/fixtures/ripgrep"),
                        ARCHIVES=str(self.work / "absent"))
        rows = self.resolve("--cache", "--no-nix", "ripgrep", "vim", status=1)
        self.assertEqual(rows, [
            self.signed["ripgrep", x86] + "\tmissing-archive\t8\t58415784",
            self.signed["ripgrep", arm] + "\tmissing-metadata\t-\t-",
            f"vim\t-\t{x86}\tunknown\t-\t-\t-\t-",
            f"vim\t-\t{arm}\tunknown\t-\t-\t-\t-",
        ])
        self.assertFalse((self.work / "absent").exists())

    def test_total_reports_only_complete_graph_sizes_and_does_not_create_cache(self):
        self.env.update(METADATA=str(self.tree / "tests/fixtures/ripgrep"),
                        ARCHIVES=str(self.work / "absent"))
        rows = self.resolve("--total", "--no-nix", "ripgrep", status=1)
        self.assertEqual(rows[0], "SYSTEM\tPROGRAMS\tCACHE\tPATHS\tNAR_BYTES\tARCHIVES\tARCHIVE_BYTES"
                                  "\tMISSING_ARCHIVES\tMISSING_BYTES\tUNRESOLVED")
        self.assertEqual(rows[1:], [
            f"{x86}\t1\tmissing-archive\t8\t58415784\t8\t13862898\t8\t13862898\t-",
            f"{arm}\t1\tmissing-metadata\t-\t-\t-\t-\t-\t-\t-",
        ])
        self.assertEqual(self.resolve("--total", "--no-nix", "ripgrep", "--system", x86, status=1), rows[:2])
        for names in (["vim"], ["ripgrep", "vim"]):
            result = self.resolve("--total", "--no-nix", "--system", x86, *names, status=1)
            self.assertEqual(result[1:], [f"{x86}\t{len(names)}\tunresolved\t-\t-\t-\t-\t-\t-\tvim"])
        self.resolve("--cache", "--total", "--no-nix", "ripgrep", status=2)
        self.assertFalse((self.work / "absent").exists())

    def test_cache_bad_metadata_or_archive_is_fatal(self):
        self.env.update(METADATA=str(self.tree / "tests/fixtures/ripgrep"), ARCHIVES=str(self.work))
        directory = self.work / "nar"
        directory.mkdir()
        (directory / "1qp62adnjfrnimm7m8qxv40qip8v5zhmaf9dvmcp0smj8zwn07f4.nar.zst").write_bytes(b"bad")
        self.resolve("--cache", "--no-nix", "hello", "ripgrep", status=2)
        self.resolve("--total", "--no-nix", "ripgrep", "vim", status=2)
        # Plain resolution authenticates only the catalogue, never the archive files.
        self.resolve("--no-nix", "hello", "ripgrep")
        self.env.pop("METADATA")
        self.env["NIT_METADATA_CACHE"] = str(directory)
        directory.chmod(0o777)
        self.resolve("--cache", "--no-nix", "ripgrep", status=2)

    def test_invalid_signature_stops_output(self):
        # A later catalogue error invalidates even the earlier built-in matches.
        header = (root / "configs/console/catalog.lock").read_text().splitlines()[0]
        directory = self.registry / header.split("\t")[4].removeprefix("sha256:")
        directory.mkdir(mode=0o700)
        (directory / "index.tsv").write_bytes(self.sample.read_bytes())
        (directory / "index.pub").write_bytes((self.tree / "tests/fixtures/demo.pub").read_bytes())
        signature = bytearray((self.tree / "tests/fixtures/demo.sig").read_bytes())
        signature[-1] ^= 1
        (directory / "index.sig").write_bytes(signature)
        self.resolve("--no-nix", "hello", "ripgrep", status=2)


if __name__ == "__main__":
    unittest.main()
