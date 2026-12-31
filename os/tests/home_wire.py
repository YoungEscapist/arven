#!/usr/bin/env python3
"""Check home transfers and the launcher's commit boundary without booting QEMU."""
from contextlib import ExitStack, redirect_stdout
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import home_vm as vm, home_wire as wire  # noqa: E402


X86 = "x86_64-linux"
ARM = "aarch64-linux"
DONE = b"NIXITH-HOME-DONE\n"
SKIP = b"NIXITH-HOME-SKIP\n" + DONE


def record(name, data=b"", kind=1):
    return struct.pack(">BHI", kind, len(name), len(data)) + name + data


def snapshot(*records):
    return b"NXHOME1\n" + struct.pack(">I", len(records)) + b"".join(records)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def frame(payload):
    return f"NIXITH-HOME-1\t{len(payload)}\t{digest(payload)}\n".encode() + payload + DONE


class Stream(io.BytesIO):
    def __init__(self, data, chunk=1):
        super().__init__(data)
        self.chunk = chunk

    def recv(self, size):
        return self.read(min(size, self.chunk))


class Wire(unittest.TestCase):
    def test_fragmented_skip_and_save(self):
        self.assertIsNone(wire.receive(Stream(SKIP)))
        for data in (snapshot(), snapshot(record(b".hidden"), record(b"a", kind=0),
                                          record(b"a.txt", DONE + SKIP + b"\0\xff"),
                                          record("a/мой файл".encode(), b"#!", 2))):
            for chunk in (1, 7, 64, 65536):
                self.assertEqual(wire.receive(Stream(frame(data), chunk)), data)

    def test_exact_snapshot_and_transport_bounds(self):
        data = snapshot(record(b"x", bytes((16 << 20) - 20)))
        self.assertEqual(len(data), 16 << 20)
        self.assertEqual(wire.receive(Stream(frame(data), 65536)), data)
        with self.assertRaises(ValueError):
            wire.validate(snapshot(record(b"x", bytes((16 << 20) - 19))))
        with self.assertRaisesRegex(ValueError, "too large"):
            wire.receive(Stream(bytes(wire.LIMIT + 1), 65536))

    def test_count_and_services_limits(self):
        records = [record(f"{i:03}".encode()) for i in range(513)]
        self.assertEqual(wire.validate(snapshot(*records[:-1])), 512)
        with self.assertRaises(ValueError):
            wire.validate(snapshot(*records))
        self.assertEqual(wire.validate(snapshot(record(b"services.nith", bytes(2 << 20)))), 1)
        for bad in (record(b"services.nith", kind=0), record(b"services.nith", bytes((2 << 20) + 1))):
            with self.assertRaises(ValueError):
                wire.validate(snapshot(bad))

    def test_path_limits(self):
        def nested(parts):
            return snapshot(*(record(b"/".join(parts[:i + 1]), kind=0) for i in range(len(parts))))

        self.assertEqual(wire.validate(nested([b"x"] * 16)), 16)
        long = [b"a" * 255] * 3 + [b"b" * 254]
        self.assertEqual(wire.validate(nested(long + [b"c"])), 5)  # 1024 bytes
        for parts in ([b"x"] * 17, [b"x" * 256], long + [b"cc"]):
            with self.assertRaises(ValueError):
                wire.validate(nested(parts))

    def test_invalid_names(self):
        for name in (b"", b".", b"..", b"/home", b"a/", b"a/.", b"a/..", b"a//b", b"a/../b",
                     b"\0", b"\x1f", b"\x7f", b"\xc2\x9f", b"\xff", b"\xc0\xaf", b"\xed\xa0\x80"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                entries = [record(b"a", kind=0)] if name.startswith(b"a/") else []
                wire.validate(snapshot(*entries, record(name)))

    def test_invalid_structure_even_with_matching_checksum(self):
        a, b = record(b"a"), record(b"b")
        for data in (b"NXHOME2\n" + bytes(4), snapshot(a) + b, snapshot(a)[:-1], snapshot(a[:6]),
                     snapshot(record(b"a", b"x"))[:-1], snapshot(record(b"a", b"x", 0)),
                     snapshot(record(b"a", kind=3)), snapshot(a, a), snapshot(b, a),
                     snapshot(record(b"a/b")), snapshot(a, record(b"a/b")),
                     snapshot(struct.pack(">BHI", 1, 1, 0xffffffff) + b"x")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                wire.unpack(frame(data))

    def test_incomplete_duplicated_or_tampered_transfer(self):
        data = snapshot(record(b"a", b"secret"))
        message = frame(data)
        size = f"\t{len(data)}\t".encode()
        for full in (SKIP, message):
            for length in range(len(full)):
                with self.subTest(length=length), self.assertRaises(ValueError):
                    wire.unpack(full[:length])
        for bad in (SKIP + DONE, message + SKIP, message + message, message + b"\0",
                    message.replace(b"secret", b"public"), message.replace(b"HOME-1", b"HOME-2"),
                    message.replace(size, b"\t0" + size[1:]), message.replace(size, b"\t1\t"),
                    message.replace(digest(data).encode(), digest(data).upper().encode())):
            with self.subTest(frame=bad), self.assertRaises(ValueError):
                wire.unpack(bad)


def newc(stream):
    header = stream.read(110)
    if header[:6] != b"070701":
        raise ValueError("invalid newc magic")
    fields = [int(header[i:i + 8], 16) for i in range(6, 110, 8)]
    name = stream.read(fields[11])
    stream.seek(-stream.tell() % 4, io.SEEK_CUR)
    data = stream.read(fields[6])
    stream.seek(-stream.tell() % 4, io.SEEK_CUR)
    return name, fields[1:5], data


class Seed(unittest.TestCase):
    def test_only_one_private_file_and_trailer(self):
        for number, data in ((0, None), (65537, snapshot(record("дом".encode(), b"data")))):
            buf = io.BytesIO()
            vm.write_seed(buf, number, data)
            self.assertEqual(buf.tell() % 512, 0)
            buf.seek(0)
            self.assertEqual(newc(buf), (b"etc/nixith/home.seed\0", [stat.S_IFREG | 0o440, 0, 1000, 1],
                                         struct.pack(">Q", number) + (data or b"")))
            name, _, payload = newc(buf)
            self.assertEqual((name, payload), (b"TRAILER!!!\0", b""))
            self.assertFalse(any(buf.read()))

    def test_reject_inconsistent_or_invalid_seed_before_writing(self):
        for number, data in ((0, snapshot()), (1, None), (1, snapshot(record(b".."))),
                             (True, snapshot()), (-1, snapshot()), (100000000, snapshot())):
            buf = io.BytesIO()
            with self.assertRaises(ValueError):
                vm.write_seed(buf, number, data)
            self.assertEqual(buf.getvalue(), b"")


# A real child receives the same descriptors as QEMU. Simulate a complete
# transfer followed by success or failure, or silence on an early shutdown.
CHILD = """
import os, sys
from pathlib import Path
message, status, bus = sys.argv[1:4]
assert bus + ",id=transfer" in sys.argv
assert "virtserialport,bus=transfer.0,nr=1,chardev=home,name=org.nixith.home" in sys.argv
for flag in ("-kernel", "-initrd"):
    path = sys.argv[sys.argv.index(flag) + 1]
    assert path.startswith("/proc/self/fd/") and Path(path).read_bytes()
channel, = (arg for arg in sys.argv if arg.startswith("socket,id=home,fd="))
fd = int(channel.split("=")[-1])
with os.fdopen(fd, "wb") as stream:
    stream.write(bytes.fromhex(message))
sys.exit(int(status))
"""


class Launcher(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.work = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.layer = self.work / "layer"
        self.layer.mkdir(mode=0o700)
        self.options = SimpleNamespace(home=self.work / "my home", restore=None, check=False)
        stack.enter_context(patch.dict(os.environ, NIXITH_HOME_X86=str(self.layer), NIXITH_HOME_ARM=str(self.layer)))
        stack.enter_context(redirect_stdout(io.StringIO()))
        self.manifest = self.layer / "manifest.json"
        self.cmd = ["unused", "-kernel", "kernel", "-initrd", "initrd"]
        self.setup_target(X86)

    def setup_target(self, target):
        self.target = target
        kernel = bytearray(1024)
        if target == ARM:
            struct.pack_into("<QQ", kernel, 16, len(kernel), 0)
            kernel[56:60] = b"ARM\x64"
            kernel[80:100] = b"Linux version 7.4.0 "
            (self.work / "Image").write_bytes(kernel)
        else:
            kernel[0x202:0x206] = b"HdrS"
            kernel[0x20e:0x210] = (0x50).to_bytes(2, "little")
            kernel[0x250:0x256] = b"7.4.0 "
        self.kernel = self.layer / "Image" if target == ARM else self.work / "bzImage"
        self.kernel.write_bytes(kernel)
        self.initrd = b"070701" + b"i" * 506
        (self.work / "initrd").write_bytes(self.initrd)
        (self.layer / "home.cpio").write_bytes(b"h" * 512)
        self.details = dict(format="nixith-home-layer-1", target=target, base=digest(self.initrd),
                            kernel=digest(kernel), layer=digest(b"h" * 512))
        self.manifest.write_text(json.dumps(self.details))
        self.meta = ({"sha256": {"initrd": self.details["base"], "Image": digest(kernel)}} if target == ARM else
                     {"initrd": self.details["base"], "objects": {"kernel": digest(kernel)}})
        self.meta["kernel"] = "7.4.0"

    def prepare(self, stack):
        store = SimpleNamespace(number=2, data=snapshot())
        return vm.prepare(stack, self.target, self.work, self.meta, self.cmd, store)

    def test_pinned_inputs_and_seals(self):
        for target in (X86, ARM):
            self.setup_target(target)
            with self.subTest(target=target), ExitStack() as stack:
                cmd, (kfd, ifd) = self.prepare(stack)
                self.assertEqual(cmd, ["unused", "-kernel", f"/proc/self/fd/{kfd}",
                                       "-initrd", f"/proc/self/fd/{ifd}"])
                seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
                for fd in (kfd, ifd):
                    self.assertEqual(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & seals, seals)
                    with self.assertRaises(PermissionError):
                        os.write(fd, b"x")
                self.assertEqual(os.read(kfd, 4096), self.kernel.read_bytes())
                (self.work / "initrd").write_bytes(b"changed")
                (self.layer / "home.cpio").unlink()
                self.assertEqual(os.read(ifd, 1024), self.initrd + b"h" * 512)
                self.assertEqual(newc(io.BytesIO(os.read(ifd, 512)))[2], struct.pack(">Q", 2) + snapshot())
            for fd in (kfd, ifd):
                with self.assertRaises(OSError):
                    os.fstat(fd)

    def test_memory_refuses_untrusted_inputs(self):
        bad = self.work / "wrong"
        bad.write_bytes(b"a")
        link = self.work / "link"
        link.symlink_to(bad)
        pipe = self.work / "fifo"
        os.mkfifo(pipe)
        empty = self.work / "empty"
        empty.touch()
        for path, data, limit in ((link, b"a", 1), (pipe, b"", 1), (empty, b"", 1),
                                  (bad, b"a", 0), (bad, b"b", 1), (self.layer, b"", 1)):
            with self.subTest(path=path, limit=limit), ExitStack() as stack, self.assertRaises(ValueError):
                vm.memory(stack, "input", [(path, digest(data), limit)])
        bad.chmod(0o666)
        with ExitStack() as stack, self.assertRaises(ValueError):
            vm.memory(stack, "input", [(bad, digest(b"a"), 1)])

    def test_swapped_input_with_identical_bytes(self):
        path = self.work / "initrd"
        replacement = self.work / "replacement"
        replacement.write_bytes(path.read_bytes())
        real_open = os.open

        def swap(name, flags):
            if name == path:
                replacement.replace(path)
            return real_open(name, flags)

        with patch.object(os, "open", swap), ExitStack() as stack, self.assertRaises(ValueError):
            vm.memory(stack, "input", [(path, self.details["base"], 512)])

    def test_manifest_and_target(self):
        good = self.manifest.read_text()
        for raw in ("{}", "[]", "b", " " * 2049 + good, "[" * 1024 + "]" * 1024,
                    '{"target":"aarch64-linux",' + good[1:]):
            self.manifest.write_text(raw)
            with self.subTest(raw=raw[:64]), ExitStack() as stack, self.assertRaises(ValueError):
                self.prepare(stack)
        for changes in (dict(extra=1), dict(format=1), dict(layer=None), dict(target=ARM),
                        dict(base="0" * 64), dict(kernel="0" * 64), dict(layer="0" * 64)):
            self.manifest.write_text(json.dumps({**self.details, **changes}))
            with self.subTest(changes=changes), ExitStack() as stack, self.assertRaises(ValueError):
                self.prepare(stack)

    def test_reject_unknown_target_and_malformed_digests_before_reading_images(self):
        with patch.object(vm, "memory", side_effect=AssertionError("unexpected image access")):
            for changes in (dict(layer="A" * 64), dict(kernel="0" * 63), dict(base=0), dict(target="test-linux")):
                self.target = changes.get("target", X86)
                self.manifest.write_text(json.dumps({**self.details, **changes}))
                with self.subTest(changes=changes), ExitStack() as stack, self.assertRaises(ValueError):
                    self.prepare(stack)

    def test_no_writable_layer_or_symlink_manifest(self):
        for path in (self.manifest, self.layer):
            path.chmod(0o777)
            with self.subTest(path=path), ExitStack() as stack, self.assertRaises(ValueError):
                self.prepare(stack)
            path.chmod(0o700)
        self.manifest.rename(self.work / "manifest")
        self.manifest.symlink_to(self.work / "manifest")
        with ExitStack() as stack, self.assertRaises(ValueError):
            self.prepare(stack)

    def test_arm_kernel_checked_after_copy(self):
        self.setup_target(ARM)
        data = self.kernel.read_bytes().replace(b"7.4.0", b"7.4.1")
        self.kernel.write_bytes(data)
        self.manifest.write_text(json.dumps(dict(self.details, kernel=digest(data))))
        with ExitStack() as stack, self.assertRaises(ValueError):
            self.prepare(stack)

    def launch(self, message, status=0):
        bus = "virtio-serial-device" if self.target == ARM else "virtio-serial-pci"
        cmd = [sys.executable, "-I", "-c", CHILD, message.hex(), str(status), bus, *self.cmd[1:]]
        return vm.launch(self.options, self.target, self.work, self.meta, cmd)

    def test_check_does_not_run_child_or_write(self):
        self.options.check = True
        with patch.object(vm, "run", side_effect=AssertionError("unexpected boot")):
            self.assertEqual(self.launch(b""), 0)
        self.assertFalse(self.options.home.exists())

    def test_headers_are_checked_even_if_all_hashes_agree(self):
        self.options.check = True
        self.kernel.write_bytes(self.kernel.read_bytes().replace(b"7.4.0 ", b"7.4.1 "))
        self.meta["objects"]["kernel"] = digest(self.kernel.read_bytes())
        self.manifest.write_text(json.dumps(dict(self.details, kernel=self.meta["objects"]["kernel"])))
        with self.assertRaisesRegex(ValueError, "kernel"):
            self.launch(SKIP)

        self.setup_target(ARM)
        (self.work / "initrd").write_bytes(b"not newc")
        self.meta["sha256"]["initrd"] = digest(b"not newc")
        self.manifest.write_text(json.dumps(dict(self.details, base=digest(b"not newc"))))
        with self.assertRaisesRegex(ValueError, "newc"):
            self.launch(SKIP)

        self.setup_target(ARM)
        (self.work / "Image").write_bytes(self.kernel.read_bytes() + b"x")
        with self.assertRaisesRegex(ValueError, "Image"):
            self.launch(SKIP)
        self.assertFalse(self.options.home.exists())

    def test_reject_short_kernel_header_before_offset_read(self):
        self.kernel.write_bytes(self.kernel.read_bytes()[:0x206])
        with self.assertRaisesRegex(ValueError, "bzImage"):
            vm.x86.kernel_version(self.kernel)

    def test_only_commit_after_done_and_clean_exit(self):
        payload = snapshot(record(b"test", b"ok"))
        message = frame(payload)
        self.assertEqual(self.launch(SKIP), 0)
        self.assertFalse(self.options.home.exists())
        for bad in (b"", message[:-1], message + DONE):
            with self.assertRaises(ValueError):
                self.launch(bad)
            self.assertFalse(self.options.home.exists())
        with self.assertRaises(RuntimeError):
            self.launch(message, status=1)
        self.assertFalse(self.options.home.exists())
        self.assertEqual(self.launch(message), 0)
        self.setup_target(ARM)
        with self.assertRaises(RuntimeError):
            self.launch(frame(snapshot()), status=2)
        self.assertEqual(self.launch(SKIP), 0)
        with vm.home_store.Store(self.options.home) as store:
            self.assertEqual((store.latest, store.data), (1, payload))


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
