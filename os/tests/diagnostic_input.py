#!/usr/bin/env python3
"""Check keyboard input staging without inserting any kernel modules."""
import lzma
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import diagnostic_input as keys  # noqa: E402


ORDER = ["evdev", "hid", "hid_generic", "usbhid", "xhci_hcd", "xhci_pci",
         "serio", "i8042", "libps2", "vivaldi_fmap", "atkbd"]


class Input(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.tree = self.work / "modules"
        self.base = self.tree / "7.4.0"
        self.ram = self.work / "ram"
        self.ram.mkdir()
        self.output = self.ram / "lib/input"
        self.index = self.base / "modules.dep"
        self.paths, self.raw = {}, {}
        rows = []
        for i, (stem, deps) in enumerate(keys.INPUT.items()):
            name = keys._name(stem)
            path = f"kernel/drivers/{stem}.ko" + (".xz" if i % 2 == 0 else "")
            self.paths[name] = path
            payload = (b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x01\x00\x3e\x00"
                       + b"vermagic=7.4.0 SMP \0name=" + name.encode()
                       + b"\0depends=" + ",".join(deps).encode() + b"\0")
            self.raw[name] = payload
            (self.base / path).parent.mkdir(parents=True, exist_ok=True)
            (self.base / path).write_bytes(lzma.compress(payload) if i % 2 == 0 else payload)
            rows.append(path + ":" + "".join(" " + self.paths[d] for d in reversed(deps)))
        # depmod order does not determine insertion order. Ignore unrequested drivers.
        self.data = "kernel/drivers/usb/storage/usb-storage.ko.xz:\n" + "\n".join(reversed(rows)) + "\n"
        self.index.write_text(self.data)

    def rejected(self):
        with self.assertRaises((ValueError, OSError)):
            keys.stage(self.ram, self.tree)
        self.assertFalse(os.path.lexists(self.output))

    def test_selected_drivers_only_in_dependency_order(self):
        self.assertEqual(keys.stage(self.ram, self.tree), ORDER)
        self.assertEqual((self.output / "order").read_text().splitlines(), ORDER)
        self.assertEqual({p.name for p in self.output.iterdir()}, {"order", *(n + ".ko" for n in ORDER)})
        for name in ORDER:
            self.assertEqual((self.output / (name + ".ko")).read_bytes(), self.raw[name])
        with self.assertRaises(FileExistsError):
            keys.stage(self.ram, self.tree)

    def test_dependency_changes_cannot_add_modules_or_redirect_paths(self):
        host = self.paths["xhci_pci"]
        dep = self.paths["xhci_hcd"]
        edge = host + ": " + dep
        for line in ("", edge + "\n" + edge, host + ":", edge + " " + dep,
                     edge + " kernel/drivers/usb/storage/usb-storage.ko.xz",
                     "../" + edge, edge + "\nupdates/xhci_pci.ko:", host + ": ../" + dep):
            with self.subTest(line=line):
                self.index.write_text(self.data.replace(edge + "\n", line + "\n" if line else ""))
                self.rejected()

    def test_module_metadata_must_match(self):
        raw = self.raw["atkbd"]
        for before, after in ((b"7.4.0 ", b"7.4.0-tkg "), (b"\x3e\x00", b"\xb7\x00"),
                              (b"name=atkbd", b"name=nvme"), (b"SMP ", b"preempt "),
                              (b"libps2", b"ata"), (b"depends=", b"name=atkbd\0depends=")):
            with self.subTest(after=after):
                (self.base / self.paths["atkbd"]).write_bytes(lzma.compress(raw.replace(before, after)))
                self.rejected()

    def test_compression_boundaries_and_whole_set_limit(self):
        with patch.object(keys, "MAX_TOTAL", 100):
            self.rejected()
        path = self.base / self.paths["evdev"]
        original = path.read_bytes()
        for data in (original + original, original[:-3], b"bad", lzma.compress(bytes(keys.MAX_MODULE + 1))):
            path.write_bytes(data)
            self.rejected()

    def test_filesystem_types_and_output_links(self):
        outside = self.work / "elsewhere"
        outside.mkdir()
        (self.ram / "lib").symlink_to(outside, target_is_directory=True)
        self.rejected()
        self.assertEqual(list(outside.iterdir()), [])
        (self.ram / "lib").unlink()
        path = self.base / self.paths["evdev"]
        path.rename(outside / "evdev")
        path.symlink_to(outside / "evdev")
        self.rejected()
        path.unlink()
        os.mkfifo(path)
        self.rejected()


if __name__ == "__main__":
    unittest.main()
