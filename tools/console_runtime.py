"""Boot the verified console media with no persistent storage on the host."""
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import uuid

import uefi_runtime as vm

APP = "BOOTX64.EFI"
MAX_APP = 112 << 20
TARGET = 512 << 20
BOUNDS = fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL


def ids(role, app):
    digest = hashlib.sha256(f"nixith-console-1\n{role}\n{app}\n".encode()).digest()
    return uuid.UUID(bytes=digest[:16], version=4), uuid.UUID(bytes=digest[16:], version=4)


def load(directory, stack, role):
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("use a private directory for this boot image")
    with vm.regular(directory / "manifest.json") as stream:
        data = json.load(stream)
    if (role not in ("diagnostic", "install") or not isinstance(data, dict)
            or data.get("format") != "nixith-console-1" or data.get("system") != vm.SYSTEM
            or data.get("version") != vm.VERSION or data.get("role") != role
            or type(data.get("bytes")) is not int or not 0 < data["bytes"] <= MAX_APP):
        raise ValueError("wrong console manifest or version")
    hashes = data.get("sha256")
    if (not isinstance(hashes, dict) or set(hashes) != {APP, vm.DISK, "kernel", "initrd"}
            or any(not isinstance(s, str) or not re.fullmatch("[0-9a-f]{64}", s) for s in hashes.values())):
        raise ValueError("invalid console digests")
    with vm.regular(directory / APP, data["bytes"]) as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != hashes[APP]:
            raise ValueError("EFI checksum mismatch")
    fd = vm.copy_input(directory / vm.DISK, hashes[vm.DISK], stack)
    vm.check_gpt(fd, ids(role, hashes[APP]))
    return fd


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


def hardware(fw, medium, *, ps2=False, tcg=False):
    for name in vm.FIRMWARE:
        seals = BOUNDS | (fcntl.F_SEAL_WRITE if name == vm.CODE else 0)
        anonymous(fw[name], name, vm.SIZES[name], seals)
    cmd = vm.firmware(fw, "type=1,product=NixithTest", tcg=tcg)
    if not ps2:
        cmd[cmd.index("-machine")+1] += ",i8042=off"
    cmd += ["-device", "VGA", "-device", "qemu-xhci,id=usb"]
    if not ps2:
        cmd += ["-device", "usb-kbd,bus=usb.0,port=1"]
    fds = list(fw.values())
    if medium is not None:
        anonymous(medium, vm.DISK, vm.SIZES[vm.DISK], BOUNDS | fcntl.F_SEAL_WRITE)
        fds.append(medium)
        cmd += ["-drive", f"if=none,id=stick,format=raw,readonly=on,file=/proc/self/fd/{medium}",
                "-device", "usb-storage,bus=usb.0,port=2,drive=stick,bootindex=1,removable=on"]
    return cmd, fds


def command(fw, medium, disk, *, tcg=False):
    args, fds = hardware(fw, medium, tcg=tcg)
    if disk is not None:
        anonymous(disk, "nx-console-preview", TARGET, BOUNDS)
        fds.append(disk)
        args += ["-drive", f"if=none,id=target,format=raw,file=/proc/self/fd/{disk},cache=writeback",
                 "-device", "virtio-blk-pci,drive=target,bootindex=2,serial=NX-preview"]
    if medium is None:
        if disk is None:
            raise ValueError("no console drive")
        args.remove("-no-reboot")
        title = "Installed console"
    else:
        title = "Installer" if disk is not None else "Hardware check"
    args[args.index("-display")+1] = "gtk,gl=off"
    args += ["-name", "NixithOS Next - " + title]
    return args, tuple(fds)


def ready(disk):
    # A cancelled or interrupted installation must not open another window.
    # This is only a handover check. The installed kernel validates both GPT
    # copies, the root filesystem identity and the login before starting users.
    return (os.pread(disk, 8, 512) == b"EFI PART"
            and os.pread(disk, 8, TARGET-512) == b"EFI PART"
            and os.pread(disk, 8, (1 << 20) + 82) == b"FAT32   "
            and os.pread(disk, 2, (1 << 20) + 510) == b"\x55\xaa"
            and os.pread(disk, 2, (129 << 20) + 1080) == b"\x53\xef")


def launch(directory, firmware, role, *, check=False, tcg=False):
    if not os.getuid() or not os.geteuid():
        raise ValueError("run the console as a normal user")

    def boot(medium, disk):
        with ExitStack() as boot_stack:
            fw = {name: vm.copy_input(firmware / name, digest, boot_stack)
                  for name, digest in vm.FIRMWARE.items()}
            cmd, fds = command(fw, medium, disk, tcg=tcg)
            if check:
                return 0
            return sp.run(cmd, pass_fds=fds, stdin=sp.DEVNULL).returncode

    with ExitStack() as stack:
        disk = new_disk(stack) if role == "install" else None
        with ExitStack() as stick:
            medium = load(directory, stick, role)
            print(f"NixithOS Next · {role} · x86-64 UEFI · Linux {vm.VERSION} · ninit", flush=True)
            if not check and disk is not None:
                print("Установите систему на vda в окне ВМ. Задайте временный пароль латиницей.")
                print("После установки появится новое окно без флешки. Диск живёт в памяти до off.", flush=True)
            result = boot(medium, disk)
        if result or check or disk is None or not ready(disk):
            return result
        print("Загрузка с vda. Команда reboot сохраняет диск, off завершает опыт.", flush=True)
        return boot(None, disk)
