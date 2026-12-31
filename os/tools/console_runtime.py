"""Boot the verified console media with no persistent storage on the host."""
from contextlib import ExitStack
import fcntl
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import stat
import struct
import subprocess as sp
import uuid
import zlib

import uefi_runtime as vm

APP = "BOOTX64.EFI"
MAX_APP = 112 << 20
TARGET = 512 << 20
BOUNDS = fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL


def ids(role, app):
    digest = hashlib.sha256(f"nixith-console-1\n{role}\n{app}\n".encode()).digest()
    return uuid.UUID(bytes=digest[:16], version=4), uuid.UUID(bytes=digest[16:], version=4)


def digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def load(directory, stack, role):
    return verified(directory, stack, role)[0]


def verified(directory, stack, role):
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("use a private directory for this boot image")
    with vm.regular(directory / "manifest.json") as stream:
        data, hashes, details = parse_manifest(stream.read(8193), role)
    with vm.regular(directory / APP, data["bytes"]) as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != hashes[APP]:
            raise ValueError("EFI checksum mismatch")
    fd = vm.copy_input(directory / vm.DISK, hashes[vm.DISK], stack)
    vm.check_gpt(fd, ids(role, hashes[APP]))
    return fd, details


def parse_manifest(raw, role):
    if not 0 < len(raw) <= 8192:
        raise ValueError("invalid console manifest length")
    try:
        data = json.loads(raw)
    except RecursionError as exc:
        raise ValueError("invalid console manifest") from exc
    if (role not in ("diagnostic", "install") or not isinstance(data, dict)
            or data.get("format") != "nixith-console-1" or data.get("system") != vm.SYSTEM
            or data.get("version") != vm.VERSION or data.get("role") != role
            or type(data.get("bytes")) is not int or not 0 < data["bytes"] <= MAX_APP):
        raise ValueError("wrong console manifest or version")
    hashes = data.get("sha256")
    if (not isinstance(hashes, dict) or set(hashes) != {APP, vm.DISK, "kernel", "initrd"}
            or not all(map(digest, hashes.values()))):
        raise ValueError("invalid console digests")
    details = data.get("details")
    if role == "install":
        if not isinstance(details, dict) or set(details) != {"esp", "system_template", "profile"}:
            raise ValueError("missing installed console metadata")
        esp, system = details["esp"], details["system_template"]
        if (not isinstance(esp, dict) or set(esp) != {"sha256", "offset"}
                or not digest(esp["sha256"]) or type(esp["offset"]) is not int
                or not 512 <= esp["offset"] <= (128 << 20) - 32
                or not isinstance(system, dict) or set(system) != {APP, "kernel", "initrd"}
                or not all(map(digest, system.values())) or system["kernel"] != hashes["kernel"]
                or not digest(details["profile"])):
            raise ValueError("invalid installed console metadata")
    elif details != {}:
        raise ValueError("unexpected diagnostic metadata")
    return data, hashes, details


def new_disk(stack):
    fd = os.memfd_create("nx-console-preview", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    os.ftruncate(fd, TARGET)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, BOUNDS)
    return fd


def anonymous(fd, name, size, seals):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink or info.st_size != size
            or os.readlink(f"/proc/self/fd/{fd}") != f"/memfd:{name} (deleted)"
            or fcntl.fcntl(fd, fcntl.F_GET_SEALS) != seals):
        raise ValueError(f"expected a bounded anonymous {name} device")


def hardware(fw, medium, *, ps2=False, tcg=False, serial=False):
    for name in vm.FIRMWARE:
        seals = BOUNDS | (fcntl.F_SEAL_WRITE if name == vm.CODE else 0)
        anonymous(fw[name], name, vm.SIZES[name], seals)
    cmd = vm.firmware(fw, "type=1,product=NixithTest", tcg=tcg)
    if not ps2:
        cmd[cmd.index("-machine")+1] += ",i8042=off"
    if not serial:
        cmd += ["-device", "VGA", "-device", "qemu-xhci,id=usb"]
        if not ps2:
            cmd += ["-device", "usb-kbd,bus=usb.0,port=1"]
    fds = list(fw.values())
    if medium is not None:
        anonymous(medium, vm.DISK, vm.SIZES[vm.DISK], BOUNDS | fcntl.F_SEAL_WRITE)
        fds.append(medium)
        cmd += ["-drive", f"if=none,id=stick,format=raw,readonly=on,file=/proc/self/fd/{medium}"]
        if not serial:
            cmd += ["-device", "usb-storage,bus=usb.0,port=2,drive=stick,bootindex=1,removable=on"]
    return cmd, fds


def command(fw, medium, disk, *, tcg=False, serial=False):
    args, fds = hardware(fw, medium, tcg=tcg, serial=serial)
    if disk is not None:
        anonymous(disk, "nx-console-preview", TARGET, BOUNDS)
        fds.append(disk)
        args += ["-drive", f"if=none,id=target,format=raw,file=/proc/self/fd/{disk},cache=writeback",
                 "-device", "virtio-blk-pci,drive=target,bootindex=2,serial=NX-preview"]
    # Headless OVMF can stall enumerating USB media. Attach the read-only
    # medium after the target, keeping vda for installation and bootindex 1
    # for the installer. Both drives still use sealed anonymous descriptors.
    if serial and medium is not None:
        args += ["-device", "virtio-blk-pci,drive=stick,bootindex=1,serial=NX-installer"]
    if medium is None:
        if disk is None:
            raise ValueError("no console drive")
        args.remove("-no-reboot")
        title = "Installed console"
    else:
        title = "Installer" if disk is not None else "Hardware check"
    args[args.index("-display")+1] = "none" if serial else "gtk,gl=off"
    args += ["-name", "NixithOS Next - " + title]
    return args, tuple(fds)


def ready(disk, template):
    """Only hand a complete, personalized system to the second QEMU process."""
    anonymous(disk, "nx-console-preview", TARGET, BOUNDS)
    last = TARGET // 512 - 1
    front = os.pread(disk, 512, 512)
    back = os.pread(disk, 512, TARGET - 512)
    if not any(front) and not any(back):
        return False
    table = os.pread(disk, 16384, 1024)
    if table != os.pread(disk, 16384, TARGET - 33 * 512):
        raise ValueError("incomplete installation, GPT tables differ")
    for h, row, mirror, start in ((front, 1, last, 2), (back, last, 1, last - 32)):
        if (h[:8] != b"EFI PART" or h[56:72] != front[56:72]
                or struct.unpack_from("<I", h, 16)[0] != zlib.crc32(h[:16] + bytes(4) + h[20:92])
                or struct.unpack_from("<QQ", h, 24) != (row, mirror)
                or struct.unpack_from("<QIII", h, 72) != (start, 128, 128, zlib.crc32(table))):
            raise ValueError("incomplete installation, invalid GPT")
    ident = uuid.UUID(bytes_le=front[56:72])
    if (ident.version != 4 or table[:16] != vm.ESP.bytes_le
            or struct.unpack_from("<QQ", table, 32) != (2048, 129*2048 - 1)
            or struct.unpack_from("<QQ", table, 160) != (129*2048, last - 2048) or any(table[256:])):
        raise ValueError("unexpected installed disk geometry")
    data_id = bytes([ident.bytes[0] ^ 0x80]) + ident.bytes[1:]
    sb = os.pread(disk, 120, (129 << 20) + 1024)
    if sb[56:60] != b"\x53\xef\x01\x00" or sb[104:120] != data_id:
        raise ValueError("missing or unclean data filesystem")
    # Normalize only the 32 personalized bytes. This covers the boot sector,
    # FATs, directories, embedded kernel and initramfs, not just signatures.
    offset = template["offset"]
    with mmap.mmap(disk, 128 << 20, access=mmap.ACCESS_READ, offset=1 << 20) as esp:
        if esp[offset:offset+32] != ident.hex.encode("ascii"):
            raise ValueError("boot image and data disk identifiers differ")
        with memoryview(esp) as view:
            actual = hashlib.sha256(view[:offset])
            actual.update(b"0123456789abcdef0123456789abcdef")
            actual.update(view[offset+32:])
        if actual.hexdigest() != template["sha256"]:
            raise ValueError("installed EFI partition verification failed")
    return True


def launch(directory, firmware, role, *, check=False, tcg=False):
    def image(stack):
        return verified(directory, stack, role)

    def inputs(stack):
        return {name: vm.copy_input(firmware / name, digest, stack)
                for name, digest in vm.FIRMWARE.items()}

    return preview(image, inputs, role, check=check, tcg=tcg)


def preview(image, inputs, role, *, check, tcg):
    """Start with private firmware on every boot. A disk survives only this call."""
    if not os.getuid() or not os.geteuid():
        raise ValueError("run the console as a normal user")

    def boot(medium, disk):
        with ExitStack() as boot_stack:
            fw = inputs(boot_stack)
            cmd, fds = command(fw, medium, disk, tcg=tcg)
            if check:
                return 0
            return sp.run(cmd, pass_fds=fds, stdin=sp.DEVNULL).returncode

    with ExitStack() as stack:
        disk = new_disk(stack) if role == "install" else None
        with ExitStack() as stick:
            medium, details = image(stick)
            print(f"NixithOS Next · {role} · x86-64 UEFI · Linux {vm.VERSION} · ninit", flush=True)
            if not check and disk is not None:
                print("Установите систему на vda в окне ВМ. Задайте временный пароль латиницей.")
                print("После установки появится новое окно без флешки. Диск живёт в памяти до off.", flush=True)
            result = boot(medium, disk)
        if result or check or disk is None:
            return result
        if not ready(disk, details["esp"]):
            print("Установка не завершена. При следующем запуске будет новый пустой диск.")
            return 1
        print("Загрузка с vda. Команда reboot сохраняет диск, off завершает опыт.", flush=True)
        return boot(None, disk)
