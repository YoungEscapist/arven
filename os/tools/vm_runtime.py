"""Shared Linux 7.4 image checks and QEMU arguments. No build dependencies."""
import hashlib
import json
import os
import re
import stat
import struct


parts = ("packages", "boot", "services", "etc", "desktop")
component_names = parts + ("kernel",)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def kernel_version(path):
    # The boot protocol puts a relative offset to the version at 0x20e.
    with path.open("rb") as stream:
        block = stream.read(0x10000)
    if len(block) < 0x210 or block[0x202:0x206] != b"HdrS":
        raise ValueError("expected an x86 Linux bzImage")
    where = 0x200 + struct.unpack_from("<H", block, 0x20e)[0]
    version = block[where:where + 128].split(b" ", 1)[0].decode("ascii")
    if not re.fullmatch(r"7\.4\.[0-9]+(?:[-+][A-Za-z0-9._+-]+)?", version):
        raise ValueError(f"this prototype uses Linux 7.4 only, got {version!r}")
    return version


def read_manifest(directory):
    """Check file types, metadata and lock. The kernel and initrd still need verification."""
    if not stat.S_ISDIR(directory.lstat().st_mode):
        raise ValueError(f"expected a generation directory: {directory}")
    for name in ("generation.json", "bzImage", "initrd", "nit.lock"):
        info = (directory / name).lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"expected a regular generation file: {name}")
        if name == "generation.json" and info.st_size > 65536:
            raise ValueError("generation manifest too large")
    meta = json.loads((directory / "generation.json").read_bytes())
    check_manifest(meta, directory / "nit.lock")
    return meta


def check_manifest(meta, lock):
    if not isinstance(meta, dict) or meta.get("format") != "nixith-generation-1":
        raise ValueError("unknown generation format")
    system = meta.get("system")
    objects = meta.get("objects")
    if (not isinstance(objects, dict) or set(objects) != set(component_names)
            or not isinstance(system, dict)
            or system.get("init") not in ("ninit", "dinit")
            or system.get("desktop") not in ("console", "iwc", "dwr-rattle")
            or not isinstance(system.get("hostname"), str)
            or not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", system["hostname"])):
        raise ValueError("malformed generation metadata")
    if any(not isinstance(d, str) or not re.fullmatch("[a-f0-9]{64}", d)
           for d in (*objects.values(), meta.get("initrd"), meta.get("lock"))):
        raise ValueError("invalid generation digest")
    if sha(lock) != meta["lock"]:
        raise ValueError("generation hash mismatch: nit.lock")


def check_payload(meta, kernel, initrd):
    if kernel_version(kernel) != meta.get("kernel"):
        raise ValueError("generation does not match the Linux 7.4 kernel")
    for name, path, digest in (("bzImage", kernel, meta["objects"]["kernel"]),
                               ("initrd", initrd, meta["initrd"])):
        if sha(path) != digest:
            raise ValueError(f"generation hash mismatch: {name}")
    return meta


def verify(meta, kernel, initrd, lock):
    """Check the same inputs in a local directory or sealed memory files."""
    check_manifest(meta, lock)
    return check_payload(meta, kernel, initrd)


def validate(directory):
    """Check a local generation before passing any paths to QEMU or GRUB."""
    return check_payload(read_manifest(directory), directory / "bzImage", directory / "initrd")


def machine(directory, network, *, interactive=False):
    return qemu(directory / "bzImage", directory / "initrd", network=network, interactive=interactive)


def qemu(kernel, initrd, *, network=False, interactive=False, software=False, memory_mib=640):
    native = os.uname().machine == "x86_64"
    accel = "kvm" if native and not software and os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
    cmd = [os.environ.get("QEMU", "qemu-system-x86_64"), "-accel", accel, "-m", str(memory_mib),
           # The local DWR Rattle binary uses AVX in its copy routine.
           "-cpu", "host" if accel == "kvm" else "max",
           "-smp", "2", "-nodefaults", "-no-user-config", "-no-reboot", "-display", "none",
           "-kernel", kernel, "-initrd", initrd,
           "-append", "console=ttyS0 quiet panic=1 rdinit=/init nixith.test=1"]
    if interactive:
        # Let Ctrl-C reach the shell instead of terminating the emulator.
        cmd += ["-chardev", "stdio,id=tty,signal=off", "-serial", "chardev:tty"]
    else:
        cmd += ["-serial", "stdio"]
    if network:
        # QEMU's restricted user network can answer DHCP locally.
        cmd += ["-netdev", "user,id=private,restrict=on", "-device", "virtio-net-pci,netdev=private"]
    else:
        cmd += ["-nic", "none"]
    return cmd
