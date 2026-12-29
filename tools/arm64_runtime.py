"""Checks and QEMU arguments for the diskless ARM64 Linux 7.4.0 console."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct

TARGET = "aarch64-linux"
SYSTEM = {"hostname": "nixith-arm64", "init": "ninit", "desktop": "console"}
VERSION = "7.4.0"
FORMAT = "nixith-arm64-1"
SAVED = "nixith-arm64-saved-1"
COMPONENTS = {"kernel", "packages", "boot", "services", "etc", "desktop"}
LIMITS = {"Image": 64 << 20, "initrd": 256 << 20, "nit.lock": 1 << 20, "generation.json": 65536}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def kernel_check(path):
    # The uncompressed arm64 Image has a 64-byte boot header. Linux may
    # include several identical banners. Reject ambiguous release strings.
    if not 64 <= path.stat().st_size <= LIMITS["Image"]:
        raise ValueError("invalid ARM64 Image length")
    data = path.read_bytes()
    if data[56:60] != b"ARM\x64":
        raise ValueError("expected an uncompressed ARM64 Linux Image")
    size, flags = struct.unpack_from("<QQ", data, 16)
    if not len(data) <= size <= 128 << 20 or flags & 1:
        raise ValueError("invalid little-endian ARM64 image header")
    versions = set(re.findall(rb"Linux version ([0-9][^ \x00\n]{0,80}) ", data))
    if versions != {VERSION.encode()}:
        raise ValueError("the ARM64 console requires Linux 7.4.0")


def check_manifest(meta, lock, *, personal=False, saved=False, user=False):
    fields = {"format", "system", "kernel", "target", "sha256"}
    if user:
        fields.add("console_uid")
        if (not saved or personal or not isinstance(meta, dict) or meta.get("console_uid") != 1000
                or meta.get("system") != {**SYSTEM, "hostname": "nixith-user"}):
            raise ValueError("invalid ARM64 user session")
    if saved:
        fields.add("objects")
    if (not isinstance(meta, dict) or set(meta) != fields
            or meta["format"] != (SAVED if saved else FORMAT) or meta["kernel"] != VERSION
            or meta["target"] != TARGET
            or not isinstance(meta["sha256"], dict) or set(meta["sha256"]) != {"Image", "initrd", "nit.lock"}):
        raise ValueError("invalid ARM64 generation")
    if saved:
        hashes = meta["objects"]
        if (not isinstance(hashes, dict) or set(hashes) != COMPONENTS
                or hashes["kernel"] != meta["sha256"]["Image"]
                or any(not isinstance(d, str) or not re.fullmatch("[a-f0-9]{64}", d) for d in hashes.values())):
            raise ValueError("invalid saved ARM64 component hashes")
    system = meta["system"]
    if (not isinstance(system, dict) or not isinstance(system.get("hostname"), str)
            or not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", system["hostname"])
            or system != {**SYSTEM, "hostname": system["hostname"]}
            or (not (personal or saved) and system != SYSTEM)):
        raise ValueError("invalid ARM64 generation system settings")
    check_file(meta, "nit.lock", lock)
    header = lock.read_bytes().split(b"\n", 1)[0].split(b"\t")
    if len(header) != 6 or header[:2] != [b"nit-lock-v1", b"nit-index-v1"] or header[3] != TARGET.encode():
        raise ValueError("expected nit-lock-v1 for aarch64-linux")


def check_file(meta, name, path):
    if not 0 < path.stat().st_size <= LIMITS[name] or sha(path) != meta["sha256"][name]:
        raise ValueError(f"invalid ARM64 generation file: {name}")


def initrd_check(initrd):
    with initrd.open("rb") as stream:
        if stream.read(6) != b"070701":
            raise ValueError("expected a newc initramfs")


def check_payload(meta, kernel, initrd):
    check_file(meta, "Image", kernel)
    check_file(meta, "initrd", initrd)
    kernel_check(kernel)
    initrd_check(initrd)


def verify(meta, kernel, initrd, lock, *, personal=False, saved=False, user=False):
    check_manifest(meta, lock, personal=personal, saved=saved, user=user)
    check_payload(meta, kernel, initrd)


def read_manifest(folder, *, personal=False, saved=False, user=False):
    """Check file types, metadata and lock. The kernel and initrd still need verification."""
    if not stat.S_ISDIR(folder.lstat().st_mode):
        raise ValueError("expected an ARM64 generation directory")
    for name, limit in LIMITS.items():
        info = (folder / name).lstat()
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError(f"unexpected ARM64 input: {name}")
    meta = json.loads((folder / "generation.json").read_bytes())
    check_manifest(meta, folder / "nit.lock", personal=personal, saved=saved, user=user)
    return meta


def validate(folder, *, personal=False, saved=False, user=False):
    meta = read_manifest(folder, personal=personal, saved=saved, user=user)
    check_payload(meta, folder / "Image", folder / "initrd")
    return meta


def qemu(kernel, initrd, *, interactive=False, executable=None, software=False, memory_mib=640):
    executable = executable or os.environ.get("QEMU_AARCH64", "qemu-system-aarch64")
    kvm = (os.uname().machine == "aarch64" and not software
           and os.access("/dev/kvm", os.R_OK | os.W_OK))
    cmd = [executable, "-machine", "virt,gic-version=3", "-accel", "kvm" if kvm else "tcg",
           "-cpu", "host" if kvm else "cortex-a72", "-smp", "2", "-m", str(memory_mib),
           "-nodefaults", "-no-user-config", "-no-reboot", "-display", "none", "-nic", "none",
           "-kernel", kernel, "-initrd", initrd,
           "-append", "console=ttyAMA0 quiet panic=1 rdinit=/init nixith.test=1"]
    if interactive:
        cmd += ["-chardev", "stdio,id=tty,signal=off", "-serial", "chardev:tty"]
    else:
        cmd += ["-serial", "stdio"]
    return cmd


def local_qemu(root):
    override = os.environ.get("QEMU_AARCH64")
    if override:
        return override
    toolkit = Path(os.environ.get("NIXITH_ARM_TOOLS", root / "build/arm-toolchain"))
    binary = toolkit / "qemu/qemu-system-aarch64"
    return str(binary.absolute()) if binary.is_file() else "qemu-system-aarch64"
