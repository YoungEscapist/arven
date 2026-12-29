#!/usr/bin/env python3
"""Exercise metadata-only estimates using local signed fixtures and a private curl replacement."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest


root = Path(__file__).resolve().parents[1]
x86 = "x86_64-linux"
ripgrep = "y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p.narinfo"
header = ("SYSTEM\tPROGRAMS\tCACHE\tPATHS\tNAR_BYTES\tARCHIVES\tARCHIVE_BYTES"
          "\tMISSING_ARCHIVES\tMISSING_BYTES\tUNRESOLVED")
estimated = f"{x86}\t1\tmissing-archive\t8\t58415784\t8\t13862898\t8\t13862898\t-"

# This program has no network code. Only serve canonical names from the test fixture.
curl = r'''
import re
import sys

args = sys.argv[1:]
with log.open("a") as out:
    print(args[-1], file=out)
if unavailable:
    sys.exit(127)
match = re.fullmatch(r"https://cache\.nixos\.org/([0-9abcdfghijklmnpqrsvwxyz]{32}\.narinfo)", args[-1])
if not match or args.count("--output") != 1 or sum("://" in arg for arg in args) != 1:
    sys.exit(22)
target = Path(args[args.index("--output") + 1])
if not target.resolve().is_relative_to(work) or target.is_symlink():
    sys.exit(23)
source = fixtures / match[1]
if not source.is_file():
    sys.exit(22)
data = source.read_bytes()
if corrupt and source.name == corrupt:
    data = data.replace(b"NarSize: 7045840", b"NarSize: 7045848")
target.write_bytes(data)
'''


class Estimate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="metadata estimate ")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.metadata = self.work / "metadata"
        self.metadata.mkdir(mode=0o700)
        self.log = self.work / "downloads"
        self.log.touch()
        self.env = dict(PATH=str(self.work), HOME=str(self.work), TMPDIR=str(self.work),
                        PYTHONDONTWRITEBYTECODE="1", NIXITH_CATALOGS=str(self.work / "registry"),
                        ARCHIVES=str(self.work / "archives"), METADATA=str(self.metadata),
                        NIT_METADATA_CACHE=str(self.work / "metadata cache"))
        for key in ("NIT", "NIT_TREE", "NITH_PROFILE_HOST"):
            if key in os.environ:
                self.env[key] = str(Path(os.environ[key]).absolute())
        tree = Path(self.env.get("NIT_TREE", root.parent / "nit-next"))
        self.fixtures = tree / "tests/fixtures/ripgrep"
        self.names = sorted(p.name for p in self.fixtures.glob("*.narinfo"))
        self.assertEqual(len(self.names), 8)
        self.fake()

    def fake(self, *, corrupt=None, unavailable=False):
        program = self.work / "curl"
        program.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                           f"work = Path({str(self.work)!r})\nfixtures = Path({str(self.fixtures)!r})\n"
                           f"log = Path({str(self.log)!r})\ncorrupt = {corrupt!r}\nunavailable = {unavailable!r}\n"
                           + curl)
        program.chmod(0o700)

    def cli(self, *args, status):
        def snapshot():
            return {p.relative_to(self.work): (p.lstat().st_ino, p.lstat().st_ctime_ns)
                    for p in self.work.rglob("*") if p != self.log}

        self.log.write_text("")
        before = snapshot()
        result = sp.run([sys.executable, "-B", root / "nixith-vm", "--state", self.work / "state", *args],
                        cwd=self.work, env=self.env, stdin=sp.DEVNULL, capture_output=True, timeout=40, text=True)
        self.assertEqual(snapshot(), before, args)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, status, (args, result.stderr))
        if status == 2:
            self.assertTrue(result.stderr)
            self.assertEqual(result.stdout, "")
        return result.stdout.splitlines()

    def fetched(self, names):
        self.assertCountEqual(self.log.read_text().splitlines(),
                              ["https://cache.nixos.org/" + name for name in names])

    def resolve(self, flag, status=1):
        return self.cli("resolve", flag, "--system", x86, "--no-nix", "ripgrep", status=status)

    def test_only_explicit_estimate_downloads_and_removes_all_transient_inputs(self):
        self.assertEqual(self.resolve("--total"), [header, f"{x86}\t1\tmissing-metadata\t-\t-\t-\t-\t-\t-\t-"])
        self.fetched([])
        self.assertEqual(self.resolve("--estimate"), [header, estimated])
        self.fetched(self.names)
        self.assertEqual(self.log.read_text().splitlines()[0], "https://cache.nixos.org/" + ripgrep)
        self.assertFalse(any(self.metadata.iterdir()))

    def test_reuses_partial_and_complete_local_metadata(self):
        (self.metadata / ripgrep).write_bytes((self.fixtures / ripgrep).read_bytes())
        self.assertEqual(self.resolve("--estimate"), [header, estimated])
        self.fetched([name for name in self.names if name != ripgrep])
        self.env["METADATA"] = str(self.fixtures)
        self.assertEqual(self.resolve("--estimate"), [header, estimated])
        self.fetched([])

    def test_corrupt_root_never_causes_dependency_downloads(self):
        self.fake(corrupt=ripgrep)
        self.resolve("--estimate", status=2)
        self.fetched([ripgrep])
        (self.metadata / ripgrep).write_bytes(b"bad")
        self.resolve("--estimate", status=2)
        self.fetched([])

    def test_transport_failure_has_no_partial_result(self):
        self.fake(unavailable=True)
        self.resolve("--estimate", status=2)
        self.fetched([ripgrep])

    def test_unresolved_names_do_not_trigger_requests_for_other_known_roots(self):
        draft = self.work / "private.nith"
        draft.write_text('packages "catalog.lock" "native" [hello, ripgrep, absent]\ntarget boot {}\n')
        draft.chmod(0o600)
        lines = self.cli("requests", "--config", draft, "--no-nix", "--estimate", status=1)
        self.assertEqual(lines, [header, *(f"{target}\t6\tunresolved\t-\t-\t-\t-\t-\t-\tabsent"
                                           for target in (x86, "aarch64-linux"))])
        self.fetched([])

    def test_network_opt_in_cannot_be_abbreviated(self):
        for short in ("--e", "--estim"):
            self.cli("resolve", "--no-nix", short, "ripgrep", status=2)
            self.cli("requests", "--config", root / "configs/user/profile.nith", "--no-nix", short, status=2)
            self.fetched([])

    def test_conflicting_reports_fail_before_downloads(self):
        requests = ["requests", "--config", root / "configs/user/profile.nith", "--no-nix", "--estimate"]
        for flag in ("--total", "--cache"):
            self.cli("resolve", "--no-nix", "--estimate", flag, "ripgrep", status=2)
            self.fetched([])
            self.cli(*requests, flag, status=2)
            self.fetched([])
        self.cli(*requests, "--archive", self.work / "missing.pyz", status=2)
        self.fetched([])


if __name__ == "__main__":
    unittest.main()
