#!/usr/bin/env python3
"""Exercise the public lab's allowlist and publication restrictions without a VM."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import image  # noqa: E402
import make_lab as lab  # noqa: E402


class Public(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.public = root / "configs/console"
        self.names = b"example\n"
        self.folder = self.work / "lab"
        self.folder.mkdir()
        self.layers = [self.work / name for name in image.parts]
        for path in self.layers:
            path.mkdir()
        self.source = self.layers[0] / lab.PROJECT.decode()
        self.source.mkdir(parents=True)
        for name in ("system.nith", "report.nith", "catalog.lock", *("etc/" + p for p in lab.personal.ETC)):
            dest = self.source / name
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes((self.public / name).read_bytes())
        lines = (self.source / "catalog.lock").read_text().splitlines()

        def lock(names):
            header = lines[0].rsplit("\t", 1)[0] + f"\t{len(names)}"
            records = [line for line in lines[1:] if line.split("\t")[0] in names]
            return ("\n".join([header, *records]) + "\n").encode()

        boot = lock(["ripgrep"])
        for dst in (self.folder / "nit.lock", self.source / "nit.lock",
                    self.layers[1] / "var/lib/nit/profiles/1/nit.lock"):
            dst.parent.mkdir(exist_ok=True, parents=True)
            dst.write_bytes(boot)
        self.medium = self.layers[1] / lab.MEDIUM.decode()
        self.medium.mkdir(parents=True)
        (self.medium / "nixpkgs.names").write_bytes(self.names)
        (self.medium / "available.lock").write_bytes(lock(lab.PROGRAMS))

    def verify(self):
        with tempfile.TemporaryDirectory(dir=self.work) as tmp:
            with (self.folder / "initrd").open("wb") as stream:
                for layer in self.layers:
                    target = Path(tmp) / layer.name
                    image.cpio(layer, target)
                    stream.write(target.read_bytes())
        lab.check_payload(self.folder, lab.X86, self.public, self.names)

    def test_exact_inputs_only(self):
        self.verify()
        for filename in ("system.nith", "report.nith", "etc/passwd", "catalog.lock", "nit.lock"):
            f = self.source / filename
            data = f.read_bytes()
            f.write_bytes(data + b"# local note\n")
            with self.assertRaises(ValueError):
                self.verify()
            f.write_bytes(data)
        (self.source / "notes").write_bytes(b"private")
        with self.assertRaises(ValueError):
            self.verify()

    def test_no_export_or_duplicates(self):
        for filename in ("lib/nixith/export-drivers", "bin/nixith-export",
                         "etc/nixith/source/report.nith", "var/lib/nit/.nit-offline/nixpkgs.names"):
            f = self.layers[-1] / filename
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"unexpected")
            with self.assertRaises(ValueError):
                self.verify()
            f.unlink()

    def test_no_incomplete_package_pool(self):
        allowed = self.medium / "available.lock"
        original = allowed.read_bytes()
        allowed.write_bytes((self.folder / "nit.lock").read_bytes())
        with self.assertRaises(ValueError):
            self.verify()
        allowed.write_bytes(original)
        (self.medium / "nixpkgs.names").unlink()
        with self.assertRaises(ValueError):
            self.verify()

    def test_fixed_profile_and_no_overwrite(self):
        existing = self.work / "my.pyz"
        existing.write_bytes(b"kept")
        env = dict(PATH="", HOME=str(self.work), TMPDIR=str(self.work), BUSYBOX="disabled",
                   PYTHONDONTWRITEBYTECODE="1")
        for cmd in ((root / "preview", "lab", "--config", "my/file"),
                    (root / "preview", "lab", "--network"),
                    (root / "preview", "lab", "--export", "mine"),
                    (root / "tools/make_lab.py", "--config", "any", existing),
                    (root / "tools/make_lab.py", existing)):
            result = sp.run([sys.executable, *cmd], cwd=self.work, env=env, capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(existing.read_bytes(), b"kept")


if __name__ == "__main__":
    unittest.main()
