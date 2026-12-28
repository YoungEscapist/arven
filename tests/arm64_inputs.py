#!/usr/bin/env python3
"""Check arm64 generation boundaries without executing any VM code."""
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import arm64  # noqa: E402
import arm64_runtime as runtime  # noqa: E402
import vm_runtime  # noqa: E402


class ArmInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generation = Path(os.environ.get("NIXITH_ARM64", root / "build/arm64")).absolute()
        cls.meta = runtime.validate(cls.generation)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.new = self.work / "copy"
        self.new.mkdir()

    def altered(self, name, data, *, rehash=False):
        for other in ("Image", "initrd", "nit.lock"):
            if name != other:
                # The test might be on a different filesystem. Never modify a shared file.
                shutil.copyfile(self.generation / other, self.new / other)
        meta = {**self.meta, "sha256": dict(self.meta["sha256"])}
        path = self.new / name
        path.write_bytes(data)
        if rehash:
            meta["sha256"][name] = runtime.sha(path)
        (self.new / "generation.json").write_text(json.dumps(meta))
        return self.new

    def test_only_arm64_and_linux_740(self):
        path = self.new / "Image"
        raw = (self.generation / "Image").read_bytes()
        for bad in (raw[:56] + b"oops" + raw[60:],
                    raw.replace(b"Linux version 7.4.0 ", b"Linux version 7.3.0 ", 1),
                    raw[:63], raw[:16] + bytes(8) + raw[24:]):
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                runtime.kernel_check(path)
        with self.assertRaises(ValueError):
            vm_runtime.kernel_version(self.generation / "Image")
        with self.assertRaises(ValueError):
            arm64.arm_elf(self.generation / "Image")

    def test_native_lock_required_even_after_rehash(self):
        lock = (self.generation / "nit.lock").read_bytes().replace(b"aarch64-linux", b"x86_64-linux")
        with self.assertRaisesRegex(ValueError, "aarch64-linux"):
            runtime.validate(self.altered("nit.lock", lock, rehash=True))

    def test_damaged_initrd_never_reaches_qemu(self):
        folder = self.altered("initrd", b"070701incomplete")
        p = sp.run([root / "preview", "arm64"], capture_output=True, timeout=10,
                   env={**os.environ, "NIXITH_ARM64": str(folder), "QEMU_AARCH64": "/missing-qemu"})
        self.assertEqual(p.returncode, 1)
        self.assertIn(b"invalid ARM64 generation file: initrd", p.stderr)

    def test_no_follow_and_no_replace(self):
        for name in runtime.LIMITS:
            (self.new / name).symlink_to(self.generation / name)
        with self.assertRaisesRegex(ValueError, "unexpected ARM64 input"):
            runtime.validate(self.new)
        with self.assertRaisesRegex(ValueError, "choose a new"):
            arm64.build(self.new)
        self.assertTrue(all((self.new / name).is_symlink() for name in runtime.LIMITS))

    def test_manifest_target_and_init(self):
        for changes in ({"kernel": "7.4.0-tkg"}, {"target": "x86_64-linux"},
                        {"system": {**runtime.SYSTEM, "init": "dinit"}}, {"sha256": []}):
            with self.assertRaisesRegex(ValueError, "invalid ARM64 generation"):
                runtime.verify({**self.meta, **changes}, None, None, None)

    def test_no_export_in_saved_generations(self):
        with self.assertRaisesRegex(ValueError, "saved ARM64"):
            arm64.build(self.work / "saved", saved=True, export_inputs=self.work / "snapshot")
        self.assertEqual(list(self.work.iterdir()), [self.new])

    def test_export_kernel_inputs(self):
        with self.assertRaisesRegex(ValueError, "--export-port"):
            arm64.export_kernel(self.new)
        config = self.new / ".config"
        config.write_text("CONFIG_VIRTIO_CONSOLE=y\nCONFIG_VIRTIO_MMIO=y\nCONFIG_VIRTIO=y\n")
        kernel = self.new / "Image"
        kernel.write_bytes(b"sample kernel")
        evidence = self.new / "provenance.json"
        inputs = {"arch": "arm64", "release": runtime.VERSION, "kernel": runtime.sha(kernel),
                  "config": runtime.sha(config), "fragment": runtime.sha(root / "kernel/arm64.config"),
                  "export_fragment": runtime.sha(root / "kernel/arm64-export.config")}
        evidence.write_text(json.dumps(inputs))
        self.assertEqual(arm64.export_kernel(self.new), kernel)
        for key in inputs:
            evidence.write_text(json.dumps({**inputs, key: "unexpected"}))
            with self.assertRaisesRegex(ValueError, "provenance"):
                arm64.export_kernel(self.new)
        config.write_text("CONFIG_VIRTIO_CONSOLE=m\nCONFIG_VIRTIO_MMIO=y\nCONFIG_VIRTIO=y\n")
        evidence.write_text(json.dumps({**inputs, "config": runtime.sha(config)}))
        with self.assertRaisesRegex(ValueError, "built-in virtio"):
            arm64.export_kernel(self.new)

    def test_diskless_command(self):
        cmd = runtime.qemu("Image", "initrd", executable="qemu-system-aarch64", software=True,
                           interactive=True)
        for key, value in (("-cpu", "cortex-a72"), ("-accel", "tcg"), ("-nic", "none"),
                           ("-machine", "virt,gic-version=3")):
            self.assertEqual(cmd[cmd.index(key) + 1], value)
        self.assertIn("console=ttyAMA0", cmd[cmd.index("-append") + 1].split())
        self.assertIn("-nodefaults", cmd)
        self.assertFalse({"-drive", "-blockdev", "-device", "-virtfs", "-netdev"} & set(cmd))

    def test_preview_modes(self):
        for flags in (["--network"], ["--live"], ["--packages"], ["--export", "test", "--network"],
                      ["--export", "test", "--check"], ["--export", "test", "--rebuild"],
                      ["--config", "ignored", "--network"], ["--source", "--tcg"]):
            result = sp.run([root / "preview", "arm64", *flags], capture_output=True,
                            timeout=10, cwd=self.work)
            self.assertEqual(result.returncode, 2, result.stderr)
        path = sp.check_output([root / "preview", "arm64", "--source"], cwd=self.work,
                               timeout=10, text=True)
        self.assertEqual(path.strip(), str(arm64.entry))


if __name__ == "__main__":
    unittest.main()
