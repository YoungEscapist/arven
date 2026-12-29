#!/usr/bin/env python3
"""Check optional profile layering without invoking the compiler, store or a VM."""
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import struct
import subprocess as sp
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from home_wire import ARM, X86, digest, newc, snapshot
from tools import home_vm


class ProfileLayer(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.work = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.home = self.work / "home"
        self.profile = self.work / "profile"
        self.home.mkdir(mode=0o700)
        self.profile.mkdir(mode=0o700)
        stack.enter_context(patch.dict(os.environ, NIXITH_HOME_X86=str(self.home),
                                       NIXITH_HOME_ARM=str(self.home), NIXITH_PROFILE_X86=str(self.profile),
                                       NIXITH_PROFILE_ARM=str(self.profile)))
        self.command = ["qemu", "-kernel", "kernel", "-initrd", "initrd"]
        self.store = SimpleNamespace(number=3, data=snapshot())
        self.base = b"b" * 512
        (self.work / "initrd").write_bytes(self.base)
        self.seed = b"h" * 512
        self.selection = b"p" * 512

    def inputs(self, target):
        kernel = bytearray(512)
        native = target == ARM
        if native:
            struct.pack_into("<QQ", kernel, 16, len(kernel), 0)
            kernel[56:60] = b"ARM\x64"
            kernel[80:100] = b"Linux version 7.4.0 "
        (self.work / ("Image" if native else "bzImage")).write_bytes(kernel)
        hashes = dict(kernel=digest(kernel))
        base = digest(self.base)
        self.meta = {"objects": hashes, "sha256": {"initrd": base}} if native else {"objects": hashes, "initrd": base}
        self.kernel = bytes(kernel)
        kernel[-1] = int(native)
        self.transfer = bytes(kernel)
        if native:
            (self.home / "Image").write_bytes(kernel)
        for folder, name, data, image in ((self.home, "home", self.seed, self.transfer),
                                          (self.profile, "profile", self.selection, self.kernel)):
            info = dict(format=f"nixith-{name}-layer-1", target=target, base=base, kernel=digest(image),
                        layer=digest(data))
            (folder / "manifest.json").write_text(json.dumps(info))
            (folder / f"{name}.cpio").write_bytes(data)

    def test_isolated_profile_or_profile_with_explicit_checkpoint(self):
        for target in (X86, ARM):
            self.inputs(target)
            for store in (None, self.store):
                with self.subTest(target=target, saving=bool(store)), ExitStack() as stack:
                    cmd, (kfd, ifd) = home_vm.prepare(stack, target, self.work, self.meta,
                                                      self.command, store, profile=True)
                    self.assertEqual(os.read(kfd, 4096), self.transfer if store else self.kernel)
                    self.assertEqual(cmd, ["qemu", "-kernel", f"/proc/self/fd/{kfd}", "-initrd",
                                           f"/proc/self/fd/{ifd}"])
                    with self.assertRaises(PermissionError):
                        os.write(ifd, b"x")
                    expected = self.base + (self.seed if store else b"") + self.selection
                    self.assertEqual(os.read(ifd, len(expected)), expected)
                    tail = os.read(ifd, 4096)
                    if store:
                        self.assertEqual(newc(io.BytesIO(tail))[2], struct.pack(">Q", 3) + snapshot())
                    else:
                        self.assertEqual(tail, b"")

    def test_mixed_layers_and_manifests_are_rejected(self):
        for target in (X86, ARM):
            self.inputs(target)
            path = self.profile / "manifest.json"
            info = json.loads(path.read_bytes())
            for change in (dict(format="nixith-home-layer-1"), dict(kernel="0" * 64),
                           dict(target=ARM if target == X86 else X86), dict(base=digest(self.seed)),
                           dict(layer=digest(self.base)), dict(extra=3)):
                path.write_text(json.dumps({**info, **change}))
                for store in (None, self.store):
                    with self.subTest(change=change), ExitStack() as stack, self.assertRaises(ValueError):
                        home_vm.prepare(stack, target, self.work, self.meta, self.command, store, profile=True)
            path.write_text(json.dumps(info))
            (self.profile / "profile.cpio").write_bytes(self.seed)
            with ExitStack() as stack, self.assertRaises(ValueError):
                home_vm.prepare(stack, target, self.work, self.meta, self.command, self.store, profile=True)

    def test_new_mode_keeps_existing_exclusions(self):
        root = Path(__file__).resolve().parents[1]
        args = [sys.executable, root / "preview"]
        env = dict(os.environ, QEMU="/missing/qemu", QEMU_AARCH64="/missing/arm")
        for flags in (["--live"], ["--rebuild"], ["--source"], ["--check"],
                      ["user", "--network"], ["user", "--nixpkgs"], ["user", "--live"],
                      ["user", "--rebuild"], ["user", "--export", self.work / "out"],
                      ["user", "--home", self.work / "save", "--history"]):
            with self.subTest(flags=flags):
                p = sp.run([*args, "--packages", *flags], cwd=self.work, stdin=sp.DEVNULL,
                           capture_output=True, timeout=10, env=env)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertNotIn(b"Traceback", p.stderr)
        path = sp.check_output([*args, "user", "--packages", "--source"], cwd=self.work, text=True, timeout=10)
        self.assertEqual(Path(path.strip()), root / "configs/user/profile.nith")
        self.assertFalse((self.work / "out").exists())
        self.assertFalse((self.work / "save").exists())


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
