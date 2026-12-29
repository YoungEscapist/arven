#!/usr/bin/env python3
"""Verify catalogue-only changes on existing Linux 7.4.0 user images, without booting them."""
import hashlib
import json
import mmap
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
import arm64_runtime as arm  # noqa: E402
import image  # noqa: E402
import local_index  # noqa: E402
import user_image  # noqa: E402
import user_pool  # noqa: E402
import user_rebase  # noqa: E402
import vm_diff  # noqa: E402


X86 = "x86_64-linux"
IMAGES = {X86: Path(os.getenv("NIXITH_USER", root / "build/user")).absolute(),
          arm.TARGET: Path(os.getenv("NIXITH_USER_ARM64", root / "build/user-arm64")).absolute()}


class UserShell(unittest.TestCase):
    def test_only_the_two_published_logout_traps_are_accepted(self):
        boot = root / "boot"
        current = (boot / "user/interactive").read_bytes()
        first = current.replace(b" && exec /bin/busybox sleep 30", b"")
        self.assertEqual(hashlib.sha256(first).hexdigest(),
                         "8d31d992ed32bc923621ef384808cf644c6b7238eb054645f47c277529710d21")
        self.assertNotEqual(first, current)
        for script in (first, current):
            self.assertEqual(image.user_interactive(script, current), current)
            for changed in (script + b"\n", script.replace(b"/bin/off", b"/bin/other"), None):
                with self.assertRaises(ValueError):
                    image.user_interactive(changed, current)


def alternate():
    """Find a local signed catalogue which also has hyperfine on both platforms."""
    for key, files in local_index.catalogues(image):
        data = files["index.tsv"].read_bytes()
        if all((t + "\thyperfine\t").encode() in data for t in IMAGES):
            return key, files
    raise unittest.SkipTest("select a local two-platform hyperfine registry with NIXITH_CATALOGS")


def contents(directory):
    return {p.name: (p.stat().st_ino, image.sha(p)) for p in directory.iterdir()}


def packages(directory):
    table = {}
    with (directory / "initrd").open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for name, mode, start, end in vm_diff.records(data, 0):
            if name is None:
                break
            if name in table:
                raise ValueError(f"duplicate boot package file: {name!r}")
            with memoryview(data)[start:end] as record:
                table[name] = (mode, hashlib.sha256(record).digest())
    return table


class Rebase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rebase-")
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.work = self.temp / "work"
        self.work.mkdir(mode=0o700)
        self.lock = self.temp / "next.lock"
        self.base = IMAGES[X86]
        self.old = (self.base / "nit.lock").read_bytes()
        ident = local_index.lock_id(self.base / "nit.lock").encode()
        self.candidate = self.old.replace(ident, b"1" * 52, 1)
        self.lock.write_bytes(self.candidate)

    def test_only_the_index_digest_can_change(self):
        candidate = self.candidate
        fields = candidate.split(b"\t", 5)
        rows = candidate.splitlines(keepends=True)
        for data in (self.old, candidate.replace(fields[2], b"a" * 40),
                     candidate.replace(X86.encode(), arm.TARGET.encode()),
                     candidate.replace(b"hello", b"other"), candidate.replace(b"ripgrep", b"rg"),
                     candidate.replace(b"\t2.12.", b"\t2.13."), candidate.replace(b"/nix/store/", b"/nix/other/"),
                     rows[0] + rows[2] + rows[1], candidate[:-1], candidate + b"\n", candidate + rows[1]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.lock.write_bytes(data)
                user_rebase.rebase(self.work, self.base, self.lock, X86)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_require_a_private_empty_workspace_and_real_inputs(self):
        alias = self.temp / "alias"
        alias.symlink_to(self.work)
        linked = self.temp / "linked"
        linked.symlink_to(self.lock)
        pipe = self.temp / "pipe"
        os.mkfifo(pipe)
        shared = self.temp / "shared"
        shared.mkdir()
        shared.chmod(0o755)
        for work, lock, target in ((alias, self.lock, X86), (shared, self.lock, X86),
                                   (self.work, linked, X86), (self.work, pipe, X86),
                                   (self.work, self.lock, arm.TARGET), (self.work, self.lock, "unknown")):
            with self.subTest(work=work, lock=lock, target=target), self.assertRaises(ValueError):
                user_rebase.rebase(work, self.base, lock, target)
        keep = self.work / "generation"
        keep.write_bytes(b"untouched")
        with self.assertRaises(ValueError):
            user_rebase.rebase(self.work, self.base, self.lock, X86)
        self.assertEqual(keep.read_bytes(), b"untouched")

    def test_reject_invalid_alternate_signature_without_publishing(self):
        key, files = alternate()
        registry = self.temp / "registry"
        registry.mkdir(mode=0o700)
        folder = registry / key
        folder.mkdir(mode=0o700)
        for name, source in files.items():
            shutil.copyfile(source, folder / name)
        (folder / "index.sig").write_bytes(bytes(64))
        self.lock.write_bytes(local_index.lock_for(image.nit_cli, files, user_pool.INITIAL, target=X86))
        with patch.dict(os.environ, NIXITH_CATALOGS=str(registry)):
            with self.assertRaises((ValueError, sp.CalledProcessError)):
                user_rebase.rebase(self.work, self.base, self.lock, X86)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_require_the_user_console_and_verified_non_package_layers(self):
        _, files = alternate()
        self.lock.write_bytes(local_index.lock_for(image.nit_cli, files, user_pool.INITIAL, target=X86))
        changed = self.temp / "changed"
        shutil.copytree(self.base, changed)
        nested = changed / "private"
        nested.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            user_rebase.rebase(nested, changed, self.lock, X86)
        self.assertEqual(list(nested.iterdir()), [])
        manifest = changed / "generation.json"
        original = json.loads(manifest.read_bytes())
        for edit in (dict(console_uid=0), dict(system=dict(original["system"], init="dinit")),
                     dict(objects=dict(original["objects"], services="0" * 64))):
            manifest.write_text(json.dumps({**original, **edit}))
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                user_rebase.rebase(self.work, changed, self.lock, X86)
            self.assertEqual(list(self.work.iterdir()), [])

    def check_target(self, target, files):
        base = IMAGES[target]
        work = self.work / target
        work.mkdir(mode=0o700)
        before = contents(base)
        entry = user_image.project(work) if target == arm.TARGET else root / "configs/console/user.nith"
        user_image.verify_public(base, target, entry, work)
        lock = local_index.lock_for(image.nit_cli, files, user_pool.INITIAL, target=target)
        self.lock.write_bytes(lock)
        scratch = work / "scratch"
        scratch.mkdir(mode=0o700)
        mask = os.umask(0o077)
        try:
            result = user_rebase.rebase(scratch, base, self.lock, target)
        finally:
            self.assertEqual(os.umask(mask), 0o077)
        self.assertEqual(list(scratch.iterdir()), [result])
        self.assertEqual({p.name for p in result.iterdir()}, set(before))
        self.assertEqual((result / "nit.lock").read_bytes(), lock)
        previous = user_rebase._validate(base, target)
        current = user_rebase._validate(result, target)
        changed = {k for k in previous["objects"] if previous["objects"][k] != current["objects"][k]}
        self.assertEqual(changed, {"packages"})
        self.assertEqual(vm_diff.contents(base, previous), vm_diff.contents(result, current))
        original, rebuilt = packages(base), packages(result)
        self.assertEqual(original.keys(), rebuilt.keys())
        locks = {b"profiles/1/nit.lock", b".nit-origin.lock", b"etc/nixith/source/nit.lock"}
        if target == arm.TARGET:
            locks.add(b"etc/nixith/source/catalog.lock")
        expected = {name: lock for name in locks}
        expected.update({b"etc/nit/" + name.encode(): path.read_bytes() for name, path in files.items()})
        for name, data in expected.items():
            self.assertEqual(rebuilt[name], (stat.S_IFREG | 0o644, hashlib.sha256(data).digest()), name)
        for name in original.keys() - expected.keys() - {b".nit-image"}:
            self.assertEqual(original[name], rebuilt[name], name)
        # Reconstruct the verified boot store independently from the larger
        # selection, including .nit-image, before preparing the optional layer.
        pool, layer = work / "pool", work / "layer"
        pool.mkdir(mode=0o700)
        layer.mkdir()
        names = tuple(sorted((*user_pool.PROGRAMS, "hyperfine")))
        self.assertGreater(user_pool.stage(pool, result, current, layer, target, names=names), 0)
        self.assertEqual((layer / "etc/nit/available.lock").read_bytes(),
                         local_index.lock_for(image.nit_cli, files, names, target=target))
        self.assertEqual(contents(base), before)
        self.assertEqual(self.lock.read_bytes(), lock)

    def test_only_catalogue_metadata_changes_on_both_targets(self):
        _, files = alternate()
        for target in IMAGES:
            with self.subTest(target=target):
                self.check_target(target, files)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
