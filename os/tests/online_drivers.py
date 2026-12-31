#!/usr/bin/env python3
"""Check Linux 7.4.0 network module staging without loading kernel modules."""
import lzma
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import diagnostic_input as validator  # noqa: E402
import online_drivers as network  # noqa: E402


ORDER = ["virtio_ring", "virtio", "failover", "net_failover", "virtio_net", "e1000", "af_packet"]
REUSED_ORDER = ["failover", "net_failover", "virtio_net", "e1000", "af_packet"]


class OnlineDrivers(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.tree = self.work / "modules"
        self.base = self.tree / "7.4.0"
        self.ram = self.work / "ram"
        self.ram.mkdir()
        self.output = self.ram / "lib/network"
        self.paths, self.raw, self.closures = {}, {}, {}
        rows = []
        for i, (stem, deps) in enumerate(network.NETWORK.items()):
            name = validator._name(stem)
            path = f"kernel/{stem}.ko" + (".xz" if i % 2 == 0 else "")
            self.paths[name] = path
            payload = (b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x01\x00\x3e\x00"
                       + b"vermagic=7.4.0 SMP preempt mod_unload \0name=" + name.encode()
                       + b"\0depends=" + ",".join(deps).encode() + b"\0")
            self.raw[name] = payload
            dest = self.base / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(lzma.compress(payload) if i % 2 == 0 else payload)
            closure = {path}
            for dep in deps:
                closure.update(self.closures[dep])
            self.closures[name] = closure
            rows.append((name, path, deps))
        self.index = self.base / "modules.dep"
        self.data = "\n".join(
            path + ":" + "".join(" " + p for p in sorted(self.closures[name] - {path}))
            for name, path, deps in reversed(rows)) + "\n"
        self.index.write_text(self.data)

    def rejected(self):
        with self.assertRaises((ValueError, OSError)):
            network.stage(self.ram, self.tree)
        self.assertFalse(os.path.lexists(self.output))

    def test_stages_complete_dependency_closure_without_storage(self):
        self.assertEqual(network.stage(self.ram, self.tree), ORDER)
        self.assertEqual((self.output / "order").read_text().splitlines(), ORDER)
        self.assertEqual({p.name for p in self.output.iterdir()}, {"order", *(n + ".ko" for n in ORDER)})
        for name in ORDER:
            self.assertEqual((self.output / (name + ".ko")).read_bytes(), self.raw[name])
        with self.assertRaises(FileExistsError):
            network.stage(self.ram, self.tree)

    def test_reuses_storage_virtio_modules(self):
        storage = self.ram / "lib/storage"
        storage.mkdir(parents=True)
        for name in network.STORAGE_DEPENDENCIES:
            (storage / (name + ".ko")).write_bytes(b"already staged")
        self.assertEqual(network.stage(self.ram, self.tree), REUSED_ORDER)
        self.assertEqual((self.output / "order").read_text().splitlines(), REUSED_ORDER)
        self.assertEqual({p.name for p in self.output.iterdir()}, {"order", *(n + ".ko" for n in REUSED_ORDER)})

    def test_dependencies_and_metadata_are_checked_before_publish(self):
        host, dep = self.paths["virtio_net"], self.paths["net_failover"]
        edge = host + ": " + " ".join(sorted(self.closures["virtio_net"] - {host}))
        for line in (host + ":", host + ": " + dep, host + ": ../" + dep,
                     "../" + host + ":", edge + "\n" + edge):
            with self.subTest(line=line):
                self.index.write_text(self.data.replace(edge + "\n", line + "\n", 1))
                self.rejected()
                self.index.write_text(self.data)

        raw = self.raw["virtio_net"]
        for before, after in ((b"name=virtio_net", b"name=e1000"),
                              (b"depends=virtio_ring", b"depends=failover"),
                              (b"7.4.0 ", b"7.4.1 "), (b"\x3e\x00", b"\xb7\x00")):
            with self.subTest(after=after):
                (self.base / self.paths["virtio_net"]).write_bytes(lzma.compress(raw.replace(before, after)))
                self.rejected()
                (self.base / self.paths["virtio_net"]).write_bytes(lzma.compress(raw))

    def test_rejects_bad_compression_and_unsafe_storage_path(self):
        path = self.base / self.paths["virtio_ring"]
        original = path.read_bytes()
        for data in (original + original, original[:-3], b"bad"):
            path.write_bytes(data)
            self.rejected()
        path.write_bytes(original)
        outside = self.work / "outside"
        outside.mkdir()
        (self.ram / "lib").rmdir()
        (self.ram / "lib").symlink_to(outside, target_is_directory=True)
        self.rejected()
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
