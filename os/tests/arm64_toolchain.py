#!/usr/bin/env python3
"""The build helper reads only pinned inputs and publishes verified copies."""
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import arm64_toolchain as sdk  # noqa: E402
import build_inputs  # noqa: E402
import arm64_programs as programs  # noqa: E402


class BuildInputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.inputs = self.work / "inputs"
        self.dest = self.work / "tools"

    def test_exact_pins(self):
        actual = sdk.pins()
        self.assertEqual(len(actual), 12)
        bad = self.work / "pins"
        with patch.object(sdk, "PINS", bad):
            for value in ({"wrong": True}, {**actual, "rust-std": {"path": 10, "nar": None}},
                          {**actual, "arm-busybox": {"path": "/tmp", "nar": "bad"}},
                          {**actual, "rust-std": {"path": "/nix/store/../escape", "nar": "bad"}}):
                bad.write_text(json.dumps(value))
                with self.assertRaises(ValueError):
                    sdk.pins()

    def test_standalone_pin_and_name_are_checked_before_transport(self):
        pin = sdk.pins()["arm-libgcc"]
        with patch.object(sp, "run", side_effect=AssertionError):
            for bad in (None, {}, {**pin, "path": "/tmp/object"}, {**pin, "nar": "sha256:../x"}):
                with self.assertRaisesRegex(ValueError, "malformed build input pin"):
                    build_inputs.unpack("firmware", bad, "nit", self.inputs, True, self.work)
            for name in ("", "incoming", ".", "..", "/absolute", "nested/input", "../other"):
                with self.assertRaisesRegex(ValueError, "invalid build input name"):
                    build_inputs.unpack(name, pin, "nit", self.inputs, True, self.work)
        self.assertFalse(list(self.work.iterdir()))

    def test_offline_empty_cache_is_not_a_network_request(self):
        with patch.object(sdk.image, "downloaded_metadata", return_value=self.work), \
                patch.object(sp, "run", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "missing"):
                sdk.build(self.dest, "unavailable", self.inputs, False)
        self.assertFalse(list(self.work.iterdir()))

    def test_never_reuse_outputs_or_place_tools_inside_the_cache(self):
        self.dest.mkdir()
        (self.dest / "original").write_text("ok")
        link = self.work / "symlink"
        link.symlink_to(self.work / "absent")
        self.inputs.mkdir()
        for folder in (self.dest, link, self.inputs / "subdir"):
            with self.assertRaisesRegex(ValueError, "new output"):
                sdk.build(folder, "absent", self.inputs, True)
        self.assertTrue(link.is_symlink())
        self.assertEqual((self.dest / "original").read_text(), "ok")

    def test_no_fetch_to_store(self):
        with patch.object(sp, "run", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "cache outside /nix"):
                sdk.build(self.dest, "unavailable", Path("/nix/store"), True)
        self.assertFalse(self.dest.exists())

    def test_no_follow_and_exact_size(self):
        member = self.work / "foo"
        member.write_bytes(b"only four")
        for size in (1, 100):
            with self.assertRaisesRegex(ValueError, "bad cache input"):
                sdk.locate("foo", [self.work], False, self.dest, size=size)
        link = self.work / "input"
        link.symlink_to(member)
        with self.assertRaisesRegex(ValueError, "bad cache input"):
            sdk.locate("input", [self.work], False, self.dest, size=member.stat().st_size)
        self.assertFalse(self.dest.exists())

    def test_object_selection_cannot_follow_links(self):
        (self.work / "real").mkdir()
        (self.work / "real/file").touch()
        (self.work / "real/link").symlink_to("file")
        (self.work / "alias").symlink_to("real")
        for member in ("alias/file", "real/link", "../foreign", "/absolute", ".", ""):
            with self.assertRaises(ValueError):
                sdk.component(self.work, member)
        with self.assertRaises(ValueError):
            build_inputs.component(self.work / "alias", "file")
        self.assertEqual(build_inputs.component(self.work, "real", directory=True), self.work / "real")
        self.assertEqual(sdk.component(self.work, "real/file"), self.work / "real/file")

    def test_incomplete_private_runtime_cannot_use_system_libraries(self):
        pin = self.work / "arm64-inputs.json"
        pin.write_bytes(sdk.PINS.read_bytes())
        ld = self.work / "ld"
        with self.assertRaisesRegex(ValueError, "loader"):
            programs.cross_wrapper(self.work, ld, self.dest)
        libs = self.work / "host-lib"
        libs.mkdir()
        (libs / "ld-linux-x86-64.so.2").touch(mode=0o700)
        with self.assertRaisesRegex(ValueError, "library"):
            programs.cross_wrapper(self.work, ld, self.dest)
        for lib in programs.HOST_LIBRARIES:
            (libs / lib).touch()
        (libs / "libc.so.6").unlink()
        (libs / "libc.so.6").symlink_to("libm.so.6")
        with self.assertRaisesRegex(ValueError, "libc.so.6"):
            programs.cross_wrapper(self.work, ld, self.dest)
        self.assertFalse(self.dest.exists())

    def test_wrong_digest_aborts_before_archive_lookup(self):
        pin = sdk.pins()["arm-busybox"]
        self.inputs.mkdir()
        (self.inputs / "metadata").mkdir()
        filename = Path(pin["path"]).name[:32] + ".narinfo"
        (self.inputs / "metadata" / filename).write_bytes(b"supplied to the simulated verifier")
        row = "\t".join([pin["path"], "sha256:" + "0" * 52, "256", "zstd", "nar/untrusted", "stub", "1"])
        with patch.object(sdk.image, "run", return_value=row), patch.object(sp, "run", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "incorrect authenticated"):
                sdk.unpack("arm-busybox", pin, "nit", self.inputs, True, self.work)
        self.assertEqual(os.listdir(self.inputs), ["metadata"])


class SignedObject(unittest.TestCase):
    """Simulate the transport while passing real bytes to an actual verifier."""

    def setUp(self):
        self.cli = Path(os.environ.get("NIT_BUILD_CACHE", sdk.image.nit / "target/native-cache/release/nit"))
        inputs = Path(os.environ.get("ARM64_INPUTS", root / "build/arm-inputs"))
        self.pin = sdk.pins()["arm-libgcc"]
        self.name = Path(self.pin["path"]).name[:32] + ".narinfo"
        self.url = "nar/" + self.pin["nar"][7:] + ".nar.zst"
        files = {self.name: inputs / "metadata" / self.name, self.url: inputs / self.url}
        if not self.cli.is_file() or not all(p.is_file() for p in files.values()):
            self.skipTest("build nit with build-cache and provide cached arm-libgcc for integration")
        self.data = {name: path.read_bytes() for name, path in files.items()}
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.local = self.base / "cache"
        self.requested = []
        self.real_run = sp.run
        self.enterContext(patch.object(sdk.image, "downloaded_metadata", return_value=self.base / "absent"))
        self.enterContext(patch.dict(os.environ, ARCHIVES=str(self.base / "absent")))
        self.enterContext(patch.object(sp, "run", side_effect=self.transport))

    def transport(self, args, **kwargs):
        if args[0] == self.cli:
            kwargs.setdefault("stderr", sp.PIPE)
            return self.real_run(args, **kwargs)
        self.assertEqual(args[:2], ["curl", "-q"])
        self.assertTrue(args[-1].startswith("https://cache.nixos.org/"))
        name = args[-1].removeprefix("https://cache.nixos.org/")
        self.requested.append(name)
        self.assertIn(name, self.data)
        self.assertEqual(int(args[args.index("--max-filesize") + 1]),
                         65536 if name == self.name else len(self.data[self.url]))
        Path(args[args.index("--output") + 1]).write_bytes(self.data[name])
        return sp.CompletedProcess(args, 0)

    def unpack(self, folder, fetch=True):
        work = self.base / folder
        work.mkdir()
        return sdk.unpack("arm-libgcc", self.pin, self.cli, self.local, fetch, work)

    def test_validated_pair_published_then_reused(self):
        first = self.unpack("first")
        self.assertEqual(self.requested, [self.name, self.url])
        self.assertEqual((self.local / "metadata" / self.name).read_bytes(), self.data[self.name])
        self.assertEqual((self.local / self.url).read_bytes(), self.data[self.url])
        self.requested.clear()
        second = self.unpack("second", fetch=False)
        self.assertEqual(self.requested, [])
        self.assertEqual((first / "lib/libgcc_s.so.1").read_bytes(), (second / "lib/libgcc_s.so.1").read_bytes())

    def test_corrupt_metadata_stops_before_archive(self):
        self.data[self.name] = self.data[self.name].replace(b"\nSig: ", b"\nBad: ")
        with self.assertRaises(sp.CalledProcessError):
            self.unpack("bad")
        self.assertEqual(self.requested, [self.name])
        self.assertFalse(self.local.exists())

    def test_corrupt_archive_never_cached(self):
        self.data[self.url] = bytes(len(self.data[self.url]))
        with self.assertRaises(sp.CalledProcessError):
            self.unpack("bad")
        self.assertEqual(self.requested, [self.name, self.url])
        self.assertFalse(self.local.exists())
        self.assertFalse((self.base / "bad/arm-libgcc").exists())


if __name__ == "__main__":
    unittest.main()
