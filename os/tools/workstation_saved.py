"""Named workstation snapshots. Only the guest can attest a clean volume close."""
from contextlib import ExitStack, nullcontext
import hashlib
import mmap
import os
import secrets
import struct
import uuid
import zlib

import console_runtime as console
import console_saved as saved

LUKS = uuid.UUID("ca7d7ccb-63ed-4c53-861c-1742536059cc")
DATA = 129 << 20


def bounded(disk):
    console.anonymous(disk, "nx-console-preview", 512 << 20, console.BOUNDS)


def empty(disk):
    # A fresh memfd is sparse. Also accept explicitly zeroed pages.
    if not os.fstat(disk).st_blocks:
        return True
    return all(os.pread(disk, saved.BLOCK, pos) == saved.ZERO
               for pos in range(0, console.TARGET, saved.BLOCK))


def derived(ident, mask):
    return uuid.UUID(bytes=bytes([ident.bytes[0] ^ mask]) + ident.bytes[1:])


def ready(disk, template):
    bounded(disk)
    last = console.TARGET // 512 - 1
    front = os.pread(disk, 512, 512)
    back = os.pread(disk, 512, last * 512)
    if not any(front) and not any(back) and empty(disk):
        return False

    protective = (bytes(446) + b"\x00\x00\x02\x00\xee\xff\xff\xff"
                  + struct.pack("<II", 1, last) + bytes(48) + b"\x55\xaa")
    if os.pread(disk, 512, 0) != protective:
        raise ValueError("invalid protective MBR")
    table = os.pread(disk, 16384, 1024)
    if table != os.pread(disk, 16384, (last - 32) * 512):
        raise ValueError("GPT tables differ")
    for h, row, mirror, start in ((front, 1, last, 2), (back, last, 1, last - 32)):
        if (struct.unpack_from("<8sII", h) != (b"EFI PART", 0x10000, 92)
                or any(h[20:24]) or any(h[92:]) or h[56:72] != front[56:72]
                or struct.unpack_from("<I", h, 16)[0] != zlib.crc32(h[:16] + bytes(4) + h[20:92])
                or struct.unpack_from("<QQQQ", h, 24) != (row, mirror, 34, last - 33)
                or struct.unpack_from("<QIII", h, 72) != (start, 128, 128, zlib.crc32(table))):
            raise ValueError("invalid workstation GPT")
    ident = uuid.UUID(bytes_le=front[56:72])
    if ident.version != 4 or any(table[256:]):
        raise ValueError("invalid workstation disk ID or extra partitions")
    for entry, kind, mask, start, end, name in (
        (table[:128], console.vm.ESP, 0x40, 2048, 129 * 2048 - 1, "Nixith Boot"),
        (table[128:256], LUKS, 0x80, 129 * 2048, last - 2048, "Nixith Data"),
    ):
        if (entry[:32] != kind.bytes_le + derived(ident, mask).bytes_le
                or struct.unpack_from("<QQQ", entry, 32) != (start, end, 0)
                or entry[56:] != name.encode("utf-16le").ljust(72, b"\0")):
            raise ValueError(f"invalid {name} partition")

    header = os.pread(disk, 208, DATA)
    if (header[:8] != b"LUKS\xba\xbe\x00\x02"
            or header[168:208] != str(derived(ident, 0x20)).encode("ascii") + bytes(4)):
        raise ValueError("missing LUKS2 header or mismatched volume UUID")
    # Normalize only the 32 personalized bytes. This covers the boot sector,
    # FATs, directories, embedded kernel and initramfs, not just signatures.
    offset = template["offset"]
    if type(offset) is not int or not 512 <= offset <= (128 << 20) - 32:
        raise ValueError("invalid EFI personalization offset")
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


def clean(disk, template):
    if not ready(disk, template):
        raise ValueError("installation incomplete, no disk was saved")


def restore(folder, disk, template):
    bounded(disk)
    if not empty(disk):
        raise ValueError("restore requires a blank guest disk")
    expected = saved.current(folder)
    if expected is None:
        if os.listdir(folder):
            raise ValueError("no completed snapshot in this nonempty VM directory")
        return None
    with os.fdopen(os.open(saved.SNAPSHOT, saved.FLAGS, dir_fd=folder), "rb") as stream:
        if saved.identity(os.fstat(stream.fileno())) != expected:
            raise ValueError("VM snapshot changed before opening")
        saved.read_disk(stream, disk, template["sha256"])
    if saved.current(folder) != expected:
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
            saved.write_disk(stream, disk, template["sha256"])
            stream.flush()
            os.fsync(fd)
        if saved.current(folder) != expected:
            raise ValueError("VM snapshot changed while the guest was running")
        if expected is None:
            # Linking a new snapshot cannot replace an existing name.
            os.link(tmp, saved.SNAPSHOT, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
        else:
            os.replace(tmp, saved.SNAPSHOT, src_dir_fd=folder, dst_dir_fd=folder)
    finally:
        try:
            os.unlink(tmp, dir_fd=folder)
        except FileNotFoundError:
            pass
    os.fsync(folder)
    return saved.current(folder)


def shutdown(boot, medium, disk):
    if boot(medium, disk) is not True:
        raise ValueError("guest did not confirm shutdown and volume close, no snapshot written")


def session(build, name, image, boot, *, check, trial=None):
    saved.name_check(name)
    location = build / "console-vms" / name / saved.SNAPSHOT
    with ExitStack() as stack:
        disk = console.new_disk(stack)
        with ExitStack() as stick:
            medium, details = image(stick)
            esp = details["esp"]
            try:
                folder = stack.enter_context(saved.directory(build, name, create=not check))
            except FileNotFoundError as exc:
                if not check:
                    raise
                raise ValueError(f"no installation saved at {location}") from exc
            previous = restore(folder, disk, esp)
            if previous is None:
                if check:
                    raise ValueError(f"no installation saved at {location}")
                print("Установите систему на vda. Укажите разные пароли входа и диска.", flush=True)
                shutdown(boot, medium, disk)
                previous = save(folder, disk, esp, None)
                print(f"Установка сохранена в {location}. Загружаю систему без ISO.", flush=True)
        with trial(disk) if trial is not None else nullcontext():
            if check:
                print(f"Снимок проверен. {location} ({previous[3]} байт)")
                return 0
            print("Для сохранения завершите работу командой off.", flush=True)
            shutdown(boot, None, disk)
        result = save(folder, disk, esp, previous)
        print(f"Сохранено в {location} ({result[3]} байт).")
        return 0
