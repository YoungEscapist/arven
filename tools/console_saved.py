"""Opt-in local snapshots for the installed console. QEMU sees RAM descriptors only."""
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import subprocess as sp
import zlib

import console_runtime as console
import uefi_runtime as vm


MAGIC = b"nixith-console-disk-1\n"
BLOCK = 1 << 20
LENGTH = struct.Struct("<I")
ZERO = bytes(BLOCK)
SNAPSHOT = "disk.nx"
FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK


def name_check(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", name):
        raise ValueError("use a VM name of 1 to 32 lowercase letters, digits or hyphens, starting with a letter")


def private_dir(stack, parent, name, create):
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
            os.fsync(parent)
        except FileExistsError:
            pass
    fd = os.open(name, FLAGS | os.O_DIRECTORY, dir_fd=parent)
    stack.callback(os.close, fd)
    meta = os.fstat(fd)
    if meta.st_uid != os.getuid() or stat.S_IMODE(meta.st_mode) != 0o700:
        raise ValueError("expected a private VM directory owned by the current user")
    return fd


@contextmanager
def directory(build, name, *, create, group="console-vms"):
    """Pin all components. Nothing supplied by the user can be a pathname."""
    name_check(name)
    if group not in ("console-vms", "tty-vms"):
        raise ValueError("invalid VM collection")
    with ExitStack() as stack:
        root = os.open(build, FLAGS | os.O_DIRECTORY)
        stack.callback(os.close, root)
        info = os.fstat(root)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("expected a user-owned build directory")
        folder = private_dir(stack, root, group, create)
        session = private_dir(stack, folder, name, create)
        try:
            fcntl.flock(session, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"VM {name} is already in use") from exc
        yield session


def identity(meta):
    if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_nlink != 1
            or stat.S_IMODE(meta.st_mode) != 0o600 or not 0 < meta.st_size <= console.TARGET + (2 << 20)):
        raise ValueError("invalid or shared VM snapshot")
    return meta.st_dev, meta.st_ino, meta.st_ctime_ns, meta.st_size


def current(folder):
    try:
        return identity(os.stat(SNAPSHOT, dir_fd=folder, follow_symlinks=False))
    except FileNotFoundError:
        return None


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("incomplete VM snapshot")
    return data


def write_disk(stream, disk, template):
    """One bounded frame per MiB. Empty frames are sparse zero extents."""
    stream.write(MAGIC)
    stream.write(bytes.fromhex(template))
    sha = hashlib.sha256()
    for pos in range(0, console.TARGET, BLOCK):
        chunk = os.pread(disk, BLOCK, pos)
        if len(chunk) != BLOCK:
            raise ValueError("guest disk ended before its expected size")
        sha.update(chunk)
        packed = b"" if chunk == ZERO else zlib.compress(chunk, level=1)
        stream.write(LENGTH.pack(len(packed)))
        stream.write(packed)
    stream.write(sha.digest())


def read_disk(stream, disk, template):
    if read_exact(stream, len(MAGIC)) != MAGIC or read_exact(stream, 32) != bytes.fromhex(template):
        raise ValueError("use this VM's original installer build, or choose another name")
    sha = hashlib.sha256()
    for pos in range(0, console.TARGET, BLOCK):
        size, = LENGTH.unpack(read_exact(stream, LENGTH.size))
        if size > BLOCK + 1024:
            raise ValueError("oversized VM snapshot block")
        if not size:
            sha.update(ZERO)
            continue
        decoder = zlib.decompressobj()
        try:
            chunk = decoder.decompress(read_exact(stream, size), BLOCK + 1)
        except zlib.error as exc:
            raise ValueError("damaged VM snapshot block") from exc
        if len(chunk) != BLOCK or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError("invalid VM snapshot block")
        if os.pwrite(disk, chunk, pos) != len(chunk):
            raise OSError("could not restore the complete guest disk")
        sha.update(chunk)
    if read_exact(stream, 32) != sha.digest() or stream.read(1):
        raise ValueError("inconsistent VM snapshot checksum or length")


def clean(disk, template):
    if not console.ready(disk, template):
        raise ValueError("installation incomplete, no disk was saved")
    flags, ro_flags = struct.unpack("<II", os.pread(disk, 8, (129 << 20) + 1024 + 96))
    if (flags & 4) or (ro_flags & 0x10000):
        raise ValueError("unclean guest shutdown, previous saved state preserved")


def restore(folder, disk, template):
    expected = current(folder)
    if expected is None:
        if os.listdir(folder):
            raise ValueError("no completed snapshot in this nonempty VM directory")
        return None
    with os.fdopen(os.open(SNAPSHOT, FLAGS, dir_fd=folder), "rb") as stream:
        if identity(os.fstat(stream.fileno())) != expected:
            raise ValueError("VM snapshot changed before opening")
        read_disk(stream, disk, template["sha256"])
    if current(folder) != expected:
        raise ValueError("VM snapshot changed during loading")
    clean(disk, template)
    return expected


def save(folder, disk, template, expected):
    clean(disk, template)
    tmp = ".save-" + secrets.token_hex(12)
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(fd, 0o600)
            write_disk(stream, disk, template["sha256"])
            stream.flush()
            os.fsync(fd)
        if current(folder) != expected:
            raise ValueError("VM snapshot changed while the guest was running")
        if expected is None:
            # Linking a new snapshot cannot replace an existing name.
            os.link(tmp, SNAPSHOT, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
        else:
            os.replace(tmp, SNAPSHOT, src_dir_fd=folder, dst_dir_fd=folder)
    finally:
        try:
            os.unlink(tmp, dir_fd=folder)
        except FileNotFoundError:
            pass
    os.fsync(folder)
    return current(folder)


def launch(build: Path, name: str, *, check, tcg):
    if not os.getuid() or not os.geteuid():
        raise ValueError("run the installed console as a normal user")
    name_check(name)
    media, firmware = build / "installer-7.4", build / "uefi-user"

    def boot(medium, disk):
        with ExitStack() as boot_stack:
            inputs = {n: vm.copy_input(firmware / n, sha, boot_stack) for n, sha in vm.FIRMWARE.items()}
            cmd, fds = console.command(inputs, medium, disk, tcg=tcg)
            if not check:
                result = sp.run(cmd, pass_fds=fds, stdin=sp.DEVNULL)
                if result.returncode:
                    raise RuntimeError(f"QEMU exited with status {result.returncode}, no snapshot written")

    def image(stick):
        return console.verified(media, stick, "install")

    return session(build, name, image, boot, check=check)


def session(build, name, image, boot, *, check, group="console-vms"):
    """Save a first install before attempting login, then only after clean shutdown."""
    name_check(name)
    with ExitStack() as stack:
        disk = console.new_disk(stack)
        with ExitStack() as stick:
            medium, details = image(stick)
            esp = details["esp"]
            try:
                folder = stack.enter_context(directory(build, name, create=not check, group=group))
            except FileNotFoundError as exc:
                if not check:
                    raise
                raise ValueError(f"no installation saved for VM {name}") from exc
            previous = restore(folder, disk, esp)
            print(f"NixithOS Next · {name} · Linux {vm.VERSION} · ninit · x86-64 UEFI", flush=True)
            if previous is None:
                if check:
                    raise ValueError(f"no installation saved for VM {name}")
                print("Установите систему на vda. Укажите временный пароль и подтвердите install vda.", flush=True)
                boot(medium, disk)
                # Retain a clean, bootable first snapshot even if a later boot
                # is interrupted or the user closes the QEMU window.
                previous = save(folder, disk, esp, None)
                print("Установка сохранена. Загружаю систему без флешки.", flush=True)
        if check:
            boot(None, disk)
            print(f"Verified {name}, {previous[3]} compressed bytes")
            return 0
        print("Для сохранения завершите работу командой off. При прерывании изменения могут пропасть.", flush=True)
        boot(None, disk)
        saved = save(folder, disk, esp, previous)
        location = "build/console-vms" if group == "console-vms" else group
        print(f"Сохранено в {location}/{name}/{SNAPSHOT} ({saved[3]} байт).")
        return 0
