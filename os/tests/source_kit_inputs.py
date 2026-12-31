#!/usr/bin/env python3
"""Exercise Source Kit through its public CLI without a VM or new guest outputs."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import unittest

from source_case import ROOT, digest

CLI = [sys.executable, "-B", ROOT / "source-kit"]
EXAMPLE = ROOT / "configs/source/xxd-render.nith"


def invoke(*args, success=True, env=None):
    child = sp.run([*CLI, *args], stdin=sp.DEVNULL, capture_output=True, timeout=30, env=env)
    if success:
        if child.returncode or b"Traceback" in child.stderr:
            raise AssertionError(f"{args}: {child.stderr[:280]!r}")
    elif child.returncode == 0 or child.stdout or b"Traceback" in child.stderr:
        raise AssertionError(f"unclean refusal {args}: {child.returncode}, {child.stdout[:70]!r}, {child.stderr[:160]!r}")
    return child


def replace(path, data):
    path.unlink()
    path.write_bytes(data)


def contents(path):
    return {entry.relative_to(path): entry.read_bytes() for entry in path.rglob("*") if entry.is_file()}


class Transfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="kit-inputs-", dir=ROOT / "build")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.source = cls.root / "implicit.nith"
        # Empty flags are the documented default. Neither comments nor
        # nearby files should appear in the normalized transfer.
        cls.source.write_text("# outside the project\n" + EXAMPLE.read_text().replace("c_array = false", ""))
        (cls.root / "not-included").write_text("unrelated")
        cls.kit = cls.root / "fresh"
        cls.project = cls.root / "initial.nxsrc"
        # This selection only needs the NAR and the small render script.
        # Invoke nix-store, but make Nix evaluation and guest launch unavailable.
        scripts = cls.root / "commands"
        scripts.mkdir()
        (scripts / "nix-store").symlink_to(shutil.which("nix-store"))
        invoke("prepare", cls.source, cls.kit, env=dict(os.environ, PATH=str(scripts)))
        invoke("export", cls.kit, cls.project)
        cls.lock = cls.kit / "build.lock"

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="kit-copy-", dir=ROOT / "build")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.moved = self.work / "Копия проекта"
        shutil.copytree(self.kit, self.moved)

    def test_move_no_nix_no_network_and_fixed_graph(self):
        original = contents(self.kit)
        self.assertEqual(len(original), 11)
        self.assertIn(b"c_array = false", original[Path("options.nith")])
        self.assertFalse(any(b"outside the project" in item for item in original.values()))
        for path in self.kit.rglob("*"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if path.is_dir() else 0o400)
        temp = dict(PATH="", LC_ALL="C", TMPDIR=str(self.work), HOME=str(self.work))
        verify = invoke("check", self.moved, "--require-build-lock", self.lock, env=temp)
        self.assertIn(b"Source inputs: 2 files,", verify.stdout)
        output = invoke("plan", self.moved, env=temp).stdout
        self.assertIn(b"node\thex\tplan-build\t", output)
        self.assertNotIn(b"node\txxd\t", output)
        self.assertNotIn(b"\tmissing", output)
        self.assertEqual(contents(self.moved), original)
        self.assertEqual(list(self.work.iterdir()), [self.moved])

    def test_project_matches_all_seven_files(self):
        data = self.project.read_bytes()
        dest = self.work / "project"
        for key in (b"native", b"false", b"86400", b"catalog.lock", b"nit.lock", b"index.tsv", b"recipe.tsv"):
            change = self.work / "edited.nxsrc"
            self.assertIn(key, data)
            change.write_bytes(data.replace(key, b"X" * len(key), 1))
            invoke("prepare", change, dest, success=False)
            self.assertFalse(dest.exists())
        self.assertFalse(list(self.work.glob(".nit-inputs-*")))

    def test_changed_files_and_keys(self):
        for name in ("meta/recipe.pub", "meta/index.pub", "meta/index.sig", "meta/recipe.sig", "meta/index.tsv",
                     "meta/recipe.tsv", "options.nith", "build.lock", "inputs.tsv"):
            file = self.moved / name
            original = file.read_bytes()
            replace(file, bytes([original[0] ^ 1]) + original[1:])
            invoke("check", self.moved, success=False)
            replace(file, original)
        for file in (self.moved / "inputs").iterdir():
            original = file.read_bytes()
            replace(file, original[:-1] + bytes([original[-1] ^ 1]))
            invoke("plan", self.moved, success=False)
            replace(file, original)
        # Rewriting the index with a new hash still cannot change a signed source.
        inputs = self.moved / "inputs"
        script, = (file for file in inputs.iterdir() if file.suffix != ".nar")
        data = b"X" * script.stat().st_size
        script.unlink()
        (inputs / digest(data)).write_bytes(data)
        table = self.moved / "inputs.tsv"
        rows = table.read_text().replace(script.name, digest(data)).splitlines(keepends=True)
        replace(table, (rows[0] + "".join(sorted(rows[1:]))).encode())
        invoke("check", self.moved, success=False)

    def test_extra_missing_symlink_fifo_and_device_names(self):
        link = self.work / "alias"
        link.symlink_to(self.moved)
        invoke("check", link, success=False)
        extra = self.moved / "etc"
        extra.mkdir()
        invoke("check", self.moved, success=False)
        extra.rmdir()
        for name in ("meta/index.pub", "options.nith", "build.lock", "inputs.tsv"):
            file = self.moved / name
            file.unlink()
            file.symlink_to(self.kit / name)
            invoke("check", self.moved, success=False)
            file.unlink()
            os.mkfifo(file)
            invoke("check", self.moved, success=False)
            replace(file, (self.kit / name).read_bytes())
        inputs = self.moved / "inputs"
        one = next(inputs.iterdir())
        one.unlink()
        invoke("check", self.moved, success=False)
        one.symlink_to(self.kit / "inputs" / one.name)
        invoke("check", self.moved, success=False)
        listing = self.moved / "inputs.tsv"
        replace(listing, listing.read_bytes().replace(one.name.encode(), b"../build.lock"))
        invoke("check", self.moved, success=False)

    def test_wrong_architecture_unknown_options_and_output(self):
        bad = self.work / "bad.nith"
        dest = self.work / "output"
        for old, new in (("x86_64-linux", "aarch64-linux"), ("c_array", "flag"), ("xxd-render", "other")):
            bad.write_text(EXAMPLE.read_text().replace(old, new, 1))
            invoke("prepare", bad, dest, success=False)
            self.assertFalse(dest.exists())
        bad.write_text(EXAMPLE.read_text().replace("false", "true"))
        invoke("prepare", bad, dest, "--require-build-lock", self.lock, success=False)
        invoke("prepare", self.source, dest, "--reuse-base", self.lock, success=False)
        self.assertFalse(dest.exists())
        invoke("check", self.moved, "--output-nar", self.lock, success=False)
        invoke("check", self.moved, "--header-nar", self.lock, success=False)
        invoke("check", self.moved, "--require-build-lock", self.project, success=False)
        invoke("check", self.moved, "--require-build-lock", self.lock, "--require-build-lock", self.lock,
               success=False)
        self.assertEqual({name.name for name in self.work.iterdir()}, {bad.name, self.moved.name})

    def test_zip_is_reproducible_with_changed_local_permissions(self):
        first = self.work / "one.zip"
        second = self.work / "two.zip"
        invoke("pack", self.moved, first, "--require-build-lock", self.lock)
        original = first.read_bytes()
        for path in self.moved.rglob("*"):
            path.chmod(0o755)
        invoke("pack", self.moved, second)
        self.assertEqual(original, second.read_bytes())
        self.assertEqual(first.stat().st_mode & 0o777, 0o400)
        invoke("pack", self.kit, first, success=False)
        self.assertEqual(original, first.read_bytes())
        self.assertEqual(invoke("plan", first).stdout, invoke("plan", self.kit).stdout)
        dest = self.work / "project.nxsrc"
        invoke("export", first, dest)
        self.assertEqual(dest.read_bytes(), self.project.read_bytes())
        folder = self.work / "after"
        invoke("unpack", first, folder, "--require-build-lock", self.lock)
        self.assertEqual(contents(folder), contents(self.kit))
        invoke("unpack", first, folder, success=False)
        self.assertEqual(contents(folder), contents(self.kit))
        invoke("check", first, "--require-build-lock", self.project, success=False)
        invoke("prepare", dest, self.work / "again.zip", "--require-build-lock", self.lock)
        self.assertEqual(original, (self.work / "again.zip").read_bytes())

    def test_changed_zip_rejected_before_publication(self):
        from io import BytesIO
        import zipfile
        original = self.work / "original.zip"
        invoke("pack", self.kit, original)
        good = original.read_bytes()
        payloads = [good[:-1], b"preamble" + good, good + b"suffix",
                    good.replace(b"build.lock", b"../outside"), good.replace(b"build.lock", b"inputs.tsv"),
                    good.replace(b"build.lock", b"build\0lock")]
        for mode, attr in ((zipfile.ZIP_DEFLATED, 0o100400), (zipfile.ZIP_STORED, 0o120777)):
            output = BytesIO()
            with zipfile.ZipFile(original) as before, zipfile.ZipFile(output, "w") as after:
                for name in before.namelist():
                    entry = zipfile.ZipInfo(name)
                    entry.external_attr = attr << 16
                    entry.compress_type = mode
                    after.writestr(entry, before.read(name))
            payloads.append(output.getvalue())
        # A canonical ZIP with matching CRCs still has to pass nit verification.
        from source_kit_zip import encode
        changed = {name.as_posix(): data for name, data in contents(self.moved).items()}
        changed["meta/recipe.sig"] = bytes(64)
        payloads.append(encode(changed))
        bad = self.work / "bad.zip"
        target = self.work / "refused"
        for payload in payloads:
            bad.write_bytes(payload)
            invoke("unpack", bad, target, success=False)
            self.assertFalse(target.exists())
        self.assertFalse((self.work / "outside").exists())
        self.assertFalse(list(self.work.glob(".nit-inputs-*")))

    def test_no_overwrites_or_partial_receipts(self):
        existing = self.work / "empty.nxsrc"
        existing.mkdir()
        link = self.work / "dangling.nxsrc"
        link.symlink_to("missing")
        for path in (existing, link, self.project):
            invoke("prepare", self.source, path, success=False)
            invoke("export", self.moved, path, success=False)
        self.assertEqual(list(existing.iterdir()), [])
        self.assertEqual(os.readlink(link), "missing")
        self.assertFalse((self.work / "missing").exists())
        target = self.work / "new.nxsrc"
        command = [*CLI, "export", self.moved, target]
        with ThreadPoolExecutor(max_workers=2) as workers:
            attempts = list(workers.map(lambda _: sp.run(command, capture_output=True, timeout=30), (1, 2)))
        self.assertEqual(sorted(child.returncode for child in attempts), [0, 1])
        self.assertEqual(target.read_bytes(), self.project.read_bytes())
        self.assertFalse(list(self.work.glob(".nit-project-*")))


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
