#!/usr/bin/env python3
"""Check offline candidate discovery through nixith-vm, independently of signed package search."""
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest


root = Path(__file__).resolve().parents[1]
x86, arm = "x86_64-linux", "aarch64-linux"


class Search(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="nixith search ")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.env = dict(PATH="", HOME=str(self.work), TMPDIR=str(self.work), PYTHONDONTWRITEBYTECODE="1",
                        NIXITH_CATALOGS=str(self.work / "registry"))
        for var in ("NIT_TREE", "NIT", "NIT_NAMES"):
            if var in os.environ:
                self.env[var] = str(Path(os.environ[var]).absolute())
        tree = Path(self.env.get("NIT_TREE", root.parent / "nit-next"))
        self.names = Path(self.env.get("NIT_NAMES", tree / "target/nixpkgs.names"))

    def search(self, *args, status=0, names=None):
        env = self.env if names is None else {**self.env, "NIT_NAMES": str(names)}
        cmd = [sys.executable, root / "nixith-vm", "--state", self.work / "state", "search", *args]

        def snapshot():
            return {p.relative_to(self.work): (p.lstat().st_ino, p.lstat().st_ctime_ns)
                    for p in self.work.rglob("*")}

        before = snapshot()
        result = sp.run(cmd, cwd=self.work, env=env, stdin=sp.DEVNULL,
                        capture_output=True, text=True, timeout=30)
        self.assertEqual(snapshot(), before, args)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, status, (args, result.stderr))
        if status != 0:
            self.assertEqual(result.stdout, "")
        if status in (0, 1):
            self.assertEqual(result.stderr, "")
        else:
            self.assertTrue(result.stderr, args)
        return result.stdout.splitlines()

    def test_prep_without_evaluator_and_no_overwrite(self):
        dest = self.work / "private/name list"
        env = dict(self.env, NIT_NAMES=str(dest))
        command = [sys.executable, root / "tools/name_snapshot.py"]

        def prepare(*args, ok=False):
            result = sp.run([*command, *args], env=env, cwd=self.work, stdin=sp.DEVNULL,
                            capture_output=True, timeout=15)
            self.assertNotIn(b"Traceback", result.stderr)
            self.assertEqual(result.returncode == 0, ok, result.stderr)
            if ok:
                self.assertIn(b"candidate attributes", result.stdout)

        bad = self.work / "incorrect"
        bad.write_bytes(self.names.read_bytes()[:-1])
        pipe = self.work / "pipe"
        os.mkfifo(pipe)
        link = self.work / "link"
        link.symlink_to(self.names)
        for value in (bad, pipe, link, self.work, self.work / "missing"):
            prepare("--from-file", value)
            self.assertFalse(os.path.lexists(dest))
            self.assertEqual(list(dest.parent.iterdir()), [])
        dest.symlink_to(self.names)
        prepare("--from-file", self.names)
        self.assertTrue(dest.is_symlink())
        dest.unlink()
        dest.write_text("already here")
        prepare("--from-file", self.names)
        self.assertEqual(dest.read_text(), "already here")
        dest.unlink()
        prepare("--from-file", self.names, ok=True)
        self.assertEqual(dest.read_bytes(), self.names.read_bytes())
        self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
        stamp = dest.stat().st_ctime_ns
        # The existing snapshot must be verified without invoking Nix or touching the file.
        prepare(ok=True)
        self.assertEqual(dest.stat().st_ctime_ns, stamp)

    def test_stale_checkout_and_nonregular_inputs(self):
        link = self.work / "names"
        link.symlink_to(self.names)
        pipe = self.work / "fifo"
        os.mkfifo(pipe)
        for path in (link, pipe, self.work):
            self.search("--nixpkgs", "vim", status=2, names=path)
        tree = Path(self.env.get("NIT_TREE", root.parent / "nit-next"))
        self.env.setdefault("NIT", str(tree / "target/release/nit"))
        self.env["NIT_TREE"] = str(self.work)
        (self.work / "catalog").mkdir()
        (self.work / "catalog/names.pin").write_bytes((tree / "catalog/names.pin").read_bytes())
        for wrong in ([], {"rev": "b" * 40}, {}):
            (self.work / "nixpkgs.json").write_text(json.dumps(wrong))
            self.search("--nixpkgs", "vim", status=2, names=self.names)

    def test_preview_modes(self):
        for args in (("apps",), ("cross",), ("demo",), ("universal",), ("dinit",),
                     ("system", "--export", "unknown"), ("arm64", "--network"),
                     ("system", "--live"), ("arm64", "--check"), ("system", "--source")):
            result = sp.run([sys.executable, root / "preview", *args, "--nixpkgs"], cwd=self.work,
                            env=self.env, stdin=sp.DEVNULL, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2, (args, result.stderr))
            self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_platforms_and_case(self):
        for target in (x86, arm):
            with self.subTest(target=target):
                self.assertEqual(self.search("--nixpkgs", "RiPgReP", "--system", target, "--limit", "1"),
                                 [f"ripgrep\t{target}\tcandidate"])
                self.assertEqual(self.search("hello", "--nixpkgs", "--system", target)[0],
                                 f"hello\t{target}\tcandidate")
        self.assertEqual(self.search("--nixpkgs", "ripgrep")[0], "ripgrep\tx86_64-linux\tcandidate")
        self.search("--nixpkgs", "nixithUnknownCandidate73041", status=1)

    def test_limits_and_order(self):
        common = self.search("--nixpkgs", "a")
        self.assertEqual(len(common), 50)
        self.assertEqual(common, self.search("--nixpkgs", "A", "--limit", "1000")[:50])
        lines = self.search("VIM", "--nixpkgs", "--limit", "1000")
        self.assertLessEqual(len(lines), 1000)
        self.assertEqual(len(set(lines)), len(lines))
        self.assertEqual(lines[0], "vim\tx86_64-linux\tcandidate")
        ranks = []
        for row in lines:
            name, system, kind = row.split("\t")
            self.assertEqual((system, kind), (x86, "candidate"))
            word = name.casefold()
            self.assertIn("vim", word)
            ranks.append(0 if word == "vim" else 1 if word.startswith("vim") else 2)
        self.assertEqual(set(ranks), {0, 1, 2})
        self.assertEqual(ranks, sorted(ranks))

    def test_invalid_options(self):
        for args in (("--nixpkgs",), ("--nixpkgs", ""), ("--nixpkgs", "vim", "--system", "unknown"),
                     ("vim", "--limit", "1"), ("--limit", "1"),
                     *(("--nixpkgs", "vim", "--limit", value) for value in ("0", "-1", "1001", "many", "+1", "01", "1_0", "١"))):
            with self.subTest(args=args):
                self.search(*args, status=2)

    def test_bad_index_cannot_emit_a_partial_result(self):
        original = self.names.read_bytes()
        copy = self.work / "копия имён"
        copy.write_bytes(original)
        self.assertEqual(self.search("--nixpkgs", "a", "--limit", "1", names=copy),
                         self.search("--nixpkgs", "a", "--limit", "1"))
        altered = bytearray(original)
        altered[-2] ^= 1
        for data in (altered, original[:-1]):
            copy.write_bytes(data)
            self.search("--nixpkgs", "a", "--limit", "1", status=2, names=copy)
        self.assertEqual(self.names.read_bytes(), original)

    def test_signed_search_is_independent(self):
        missing = self.work / "not-present"
        self.assertEqual(self.search("Grep", names=missing), ["ripgrep\t15.2.0\tx86_64-linux"])
        self.assertEqual(self.search("Hello", "--system", arm, names=missing), ["hello\t2.12.3\taarch64-linux"])
        self.assertEqual([row.split("\t")[0] for row in self.search(names=missing)],
                         ["fd", "hello", "jq", "ripgrep", "tree"])
        self.search("vim", status=1, names=missing)
        self.search("--nixpkgs", "vim", status=2, names=missing)


if __name__ == "__main__":
    unittest.main()
