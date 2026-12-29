#!/usr/bin/env python3
"""Storage module staging and GPT integration checks for the console installer."""
import lzma
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_drivers as storage  # noqa: E402
import diagnostic_input as validator  # noqa: E402


ORDER = [
    "virtio_ring", "virtio", "virtio_pci_legacy_dev", "virtio_pci_modern_dev",
    "virtio_pci", "virtio_blk", "scsi_common", "scsi_mod", "sd_mod",
    "libata", "libahci", "ahci", "nvme_auth", "nvme_keyring", "nvme_core",
    "nvme", "jbd2", "mbcache", "crc16", "ext4", "nls_cp437",
    "nls_iso8859_1", "fat", "vfat",
]
STEMS = [
    "virtio_ring", "virtio", "virtio_pci_legacy_dev", "virtio_pci_modern_dev",
    "virtio_pci", "virtio_blk", "scsi_common", "scsi_mod", "sd_mod",
    "libata", "libahci", "ahci", "nvme-auth", "nvme-keyring", "nvme-core",
    "nvme", "jbd2", "mbcache", "crc16", "ext4", "nls_cp437",
    "nls_iso8859-1", "fat", "vfat",
]


class ConsoleStorage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.tree = self.work / "modules"
        self.base = self.tree / "7.4.0"
        self.ram = self.work / "ram"
        self.ram.mkdir()
        self.output = self.ram / "lib/storage"
        self.paths, self.raw = {}, {}
        rows = []
        for i, (stem, deps) in enumerate(storage.STORAGE.items()):
            name = validator._name(stem)
            path = f"kernel/{stem}.ko" + (".xz" if i % 2 == 0 else "")
            self.paths[name] = path
            payload = (b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x01\x00\x3e\x00"
                       + b"vermagic=7.4.0 SMP \0name=" + name.encode()
                       + b"\0depends=" + ",".join(deps).encode() + b"\0")
            self.raw[name] = payload
            dest = self.base / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(lzma.compress(payload) if i % 2 == 0 else payload)
            rows.append((name, path, deps))
        self.index = self.base / "modules.dep"
        closures = {}
        for stem, deps in storage.STORAGE.items():
            name = validator._name(stem)
            closure = {self.paths[name]}
            for dep in deps:
                closure.update(closures[dep])
            closures[name] = closure
        self.index.write_text("kernel/drivers/usb/storage/usb-storage.ko.xz:\n" + "\n".join(
            path + ":" + "".join(" " + p for p in sorted(closures[name] - {path}))
            for name, path, deps in reversed(rows)) + "\n")

    def test_exact_allowlist_order_and_single_application(self):
        self.assertEqual(len(storage.STORAGE), 24)
        self.assertEqual([x.rsplit("/", 1)[-1] for x in storage.STORAGE], STEMS)
        self.assertFalse(any(x.rsplit("/", 1)[-1] in {"usb_storage", "uas"} for x in storage.STORAGE))
        self.assertEqual(storage.stage(self.ram, self.tree), ORDER)
        self.assertEqual((self.output / "order").read_text().splitlines(), ORDER)
        self.assertEqual({p.name for p in self.output.iterdir()}, {"order", *(n + ".ko" for n in ORDER)})
        for name in ORDER:
            self.assertEqual((self.output / (name + ".ko")).read_bytes(), self.raw[name])
        with self.assertRaises(FileExistsError):
            storage.stage(self.ram, self.tree)

    def test_gpt_layout_with_sgdisk(self):
        rustc = shutil.which("rustc")
        sgdisk = shutil.which("sgdisk")
        if not rustc or not sgdisk:
            self.skipTest("rustc and sgdisk are required for GPT integration")
        harness = self.work / "layout_harness.rs"
        binary = self.work / "layout_harness"
        harness.write_text('''#[path = "LAYOUT"] pub mod layout;\nfn main() {\n let g = layout::layout(512 * 1024 * 1024, [3;16], [1;16], [2;16]).unwrap();\n let mut f = std::fs::OpenOptions::new().write(true).open(std::env::args().nth(1).unwrap()).unwrap();\n use std::io::{Seek,SeekFrom,Write}; f.write_all(&g.front).unwrap();\n f.seek(SeekFrom::End(-(g.back.len() as i64))).unwrap(); f.write_all(&g.back).unwrap();\n}\n'''.replace("LAYOUT", str(ROOT / "console_install/layout.rs")))
        subprocess.run([rustc, "--edition=2021", str(harness), "-o", str(binary)], check=True, capture_output=True, text=True)
        image = self.work / "gpt.img"
        with image.open("wb") as f:
            f.truncate(512 * 1024 * 1024)
        subprocess.run([str(binary), str(image)], check=True, capture_output=True, text=True)
        verify = subprocess.run([sgdisk, "--verify", str(image)], check=True, capture_output=True, text=True)
        self.assertIn("No problems found", verify.stdout + verify.stderr)
        first = subprocess.run([sgdisk, "-i", "1", str(image)], check=True, capture_output=True, text=True).stdout
        second = subprocess.run([sgdisk, "-i", "2", str(image)], check=True, capture_output=True, text=True).stdout
        self.assertIn("EFI system partition", first)
        self.assertIn("Nixith Boot", first)
        self.assertIn("Linux filesystem", second)
        self.assertIn("Nixith Data", second)


if __name__ == "__main__":
    unittest.main()
