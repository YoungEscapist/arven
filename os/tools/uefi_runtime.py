"""Launch a verified x86-64 lab or personal session under isolated QEMU firmware."""
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import uuid


FORMAT = "nixith-uefi-lab-1"
USER_FORMAT = "nixith-uefi-user-1"
SYSTEM = "x86_64-linux"
VERSION = "7.4.0"
SERIAL = "NixithNextLab74"
USER_SERIAL = "NixithNextUser74"
DISK = "disk.raw"
CODE = "OVMF_CODE.fd"
VARS = "OVMF_VARS.fd"
SECTOR = 512
OFFSET = 1 << 20
PAYLOADS = ("lab", "BOOTX64.EFI", "bzImage", "initrd")
USER_PAYLOADS = ("profile", *PAYLOADS[1:])
ESP = uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b")
SIZES = {DISK: 128 << 20, CODE: 3653632, VARS: 540672}
FIRMWARE = {CODE: "1416200fad6e631b239ec33d64f9cc2f728141925208d8c26acdd9b4571f4908",
            VARS: "5d2ac383371b408398accee7ec27c8c09ea5b74a0de0ceea6513388b15be5d1e"}


def regular(path, size=None):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022
            or (info.st_size != size if size is not None else not 0 < info.st_size <= 8192)):
        raise ValueError(f"expected a trusted regular UEFI input: {path.name}")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    stream = os.fdopen(descriptor, "rb")
    if not os.path.samestat(info, os.fstat(descriptor)):
        stream.close()
        raise ValueError(f"UEFI input changed: {path.name}")
    return stream


def manifest(directory, *, user=False):
    expected = USER_FORMAT if user else FORMAT
    payloads = USER_PAYLOADS if user else PAYLOADS
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022
            or {f.name for f in directory.iterdir()} != {*SIZES, "manifest.json"}):
        raise ValueError("use a complete user-owned UEFI directory")
    with regular(directory / "manifest.json") as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError("oversized UEFI manifest")
    try:
        data = json.loads(raw)
    except RecursionError as exc:
        raise ValueError("invalid UEFI manifest") from exc
    if (not isinstance(data, dict) or set(data) != {"format", "system", "kernel", "sha256"}
            or data["format"] != expected or data["system"] != SYSTEM or data["kernel"] != VERSION
            or not isinstance(data["sha256"], dict)):
        raise ValueError(f"expected a {expected} image for x86-64 Linux {VERSION}")
    hashes = data["sha256"]
    if (set(hashes) != {*SIZES, *payloads}
            or any(not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value)
                   for value in hashes.values()) or not FIRMWARE.items() <= hashes.items()):
        raise ValueError("invalid UEFI digests or firmware")
    return hashes


def copy_input(path, digest, stack):
    with regular(path, SIZES[path.name]) as source:
        return copy_stream(source, path.name, digest, stack)


def copy_stream(source, name, digest, stack):
    """Bound and seal either a regular input or a member of the portable image."""
    size = SIZES[name]
    fd = os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    checksum = hashlib.sha256()
    with os.fdopen(fd, "wb", closefd=False) as out:
        while chunk := source.read(1 << 20):
            if out.tell() + len(chunk) > size:
                raise ValueError(f"oversized {name}")
            checksum.update(chunk)
            out.write(chunk)
        if out.tell() != size or checksum.hexdigest() != digest:
            raise ValueError(f"unexpected size or digest of {name}")
    os.lseek(fd, 0, os.SEEK_SET)
    seals = fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL
    # The firmware's only writable storage is a fresh anonymous copy.
    if name != VARS:
        seals |= fcntl.F_SEAL_WRITE
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, seals)
    return fd


def identifiers(hashes):
    """Tie both GPT IDs to the exact build inputs recorded by the local builder."""
    user = "profile" in hashes
    payloads = USER_PAYLOADS if user else PAYLOADS
    # Keep the original lab IDs stable. Never accept a relabelled lab as a user disk.
    prefix = b"nixith-uefi-user-1\0" if user else b""
    if "installer" in hashes:
        if user or "lab" in hashes:
            raise ValueError("ambiguous UEFI disk role")
        payloads = ("installer", *PAYLOADS[1:])
        prefix = b"nixith-uefi-installer-1\0"
    digest = hashlib.sha256(prefix + b"".join(bytes.fromhex(hashes[key]) for key in payloads)).digest()
    return uuid.UUID(bytes=digest[:16], version=4), uuid.UUID(bytes=digest[16:], version=4)


def check_layout(fd, hashes):
    # This launcher accepts only the builder's single-partition layout. The
    # whole-disk digest is checked first. We never mount or probe host devices.
    check_gpt(fd, identifiers(hashes))


def check_gpt(fd, ids):
    disk, esp = ids
    header = os.pread(fd, SECTOR, SECTOR)
    table = os.pread(fd, 128 * 128, 2 * SECTOR)
    bounds = (OFFSET // SECTOR, (SIZES[DISK] - OFFSET) // SECTOR - 1)
    if (header[:8] != b"EFI PART" or header[56:72] != disk.bytes_le
            or header[72:88] != struct.pack("<QII", 2, 128, 128)
            or table[:32] != ESP.bytes_le + esp.bytes_le
            or table[32:48] != struct.pack("<QQ", *bounds) or any(table[128:])):
        raise ValueError("unexpected GPT layout or mismatched UEFI inputs")


def load(directory, stack, *, user=False):
    hashes = manifest(directory, user=user)
    files = {name: copy_input(directory / name, hashes[name], stack) for name in SIZES}
    check_layout(files[DISK], hashes)
    return files


def firmware(files, smbios, *, tcg=False):
    kvm = not tcg and os.uname().machine == "x86_64" and os.access("/dev/kvm", os.R_OK | os.W_OK)
    return [os.environ.get("QEMU", "qemu-system-x86_64"), "-machine", "q35",
            "-accel", "kvm" if kvm else "tcg", "-cpu", "host" if kvm else "max",
            "-smp", "2", "-m", "1024", "-nodefaults", "-no-user-config", "-no-reboot",
            "-display", "none", "-nic", "none", "-monitor", "none",
            "-smbios", smbios,
            "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file=/proc/self/fd/{files[CODE]}",
            "-drive", f"if=pflash,unit=1,format=raw,file=/proc/self/fd/{files[VARS]}"]


def command(files, *, tcg=False, user=False):
    serial = USER_SERIAL if user else SERIAL
    return firmware(files, "type=1,serial=" + serial, tcg=tcg) + [
            "-drive", f"if=none,id=lab,format=raw,readonly=on,file=/proc/self/fd/{files[DISK]}",
            "-device", "virtio-blk-pci,drive=lab,bootindex=1,serial=" + serial,
            "-chardev", "stdio,id=tty,signal=off", "-serial", "chardev:tty"]


def launch(directory, *, check, tcg, user=False):
    with ExitStack() as stack:
        files = load(directory, stack, user=user)
        session = "demo (UID 1000)" if user else "root"
        print(f"Verified NixithOS Next · UEFI · Linux {VERSION} · ninit · {SYSTEM} · {session} · offline", flush=True)
        if check:
            return 0
        args = command(files, tcg=tcg, user=user)
        if not shutil.which(args[0]):
            raise ValueError(f"missing QEMU for x86-64: {args[0]}")
        print(f"Тестовая консоль {session} без пароля. Изменения исчезнут после выключения.")
        print("Справка — commands. Выход — off.", flush=True)
        for fd in files.values():
            os.set_inheritable(fd, True)
        os.execvp(args[0], args)
