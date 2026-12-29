"""Verify installed Linux 7.4.0 console media on an anonymous test disk."""
import fcntl
import hashlib
import mmap
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import tempfile
import uuid
import zlib


SECTOR = 512
MIB = 1 << 20
ESP_OFFSET = MIB
ESP_SIZE = 128 * MIB
DATA_OFFSET = ESP_OFFSET + ESP_SIZE
TABLE_SIZE = 128 * 128
TABLE_SECTORS = TABLE_SIZE // SECTOR
ESP_TYPE = uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b")
DATA_TYPE = uuid.UUID("0fc63daf-8483-4772-8e79-3d69d8477de4")
SEALS = fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL
MARKER = b"nixith.id="
TEMPLATE_ID = b"0123456789abcdef0123456789abcdef"


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _read(fd, size, offset):
    data = os.pread(fd, size, offset)
    _require(len(data) == size, "short read from anonymous guest disk")
    return data


def _header(fd, here, other, table_lba, last):
    header = _read(fd, SECTOR, here * SECTOR)
    signature, revision, size, crc, reserved = struct.unpack_from("<8sIIII", header)
    _require((signature, revision, size, reserved) == (b"EFI PART", 0x10000, 92, 0)
             and not any(header[size:]), f"invalid GPT header at LBA {here}")
    _require(zlib.crc32(header[:16] + bytes(4) + header[20:size]) == crc,
             f"GPT header CRC mismatch at LBA {here}")
    bounds = struct.unpack_from("<QQQQ", header, 24)
    _require(bounds == (here, other, 2 + TABLE_SECTORS, last - TABLE_SECTORS - 1),
             f"invalid GPT bounds at LBA {here}")
    entries, count, entry_size, table_crc = struct.unpack_from("<QIII", header, 72)
    _require((entries, count, entry_size) == (table_lba, 128, 128),
             f"invalid GPT table geometry at LBA {here}")
    table = _read(fd, TABLE_SIZE, table_lba * SECTOR)
    _require(zlib.crc32(table) == table_crc, f"GPT table CRC mismatch at LBA {table_lba}")
    return uuid.UUID(bytes_le=header[56:72]), table


def _partition_id(disk, mask):
    return uuid.UUID(bytes=bytes([disk.bytes[0] ^ mask]) + disk.bytes[1:])


def _gpt(fd, size):
    _require(512 * MIB <= size <= 16 << 40 and size % SECTOR == 0,
             "invalid installed disk size")
    last = size // SECTOR - 1
    mbr = _read(fd, SECTOR, 0)
    entry = b"\x00\x00\x02\x00\xee\xff\xff\xff" + struct.pack("<II", 1, min(last, 0xffffffff))
    _require(mbr == bytes(446) + entry + bytes(48) + b"\x55\xaa", "invalid protective MBR")

    disk, table = _header(fd, 1, last, 2, last)
    _require(_header(fd, last, 1, last - TABLE_SECTORS, last) == (disk, table),
             "primary and backup GPT differ")
    _require(disk.variant == uuid.RFC_4122 and disk.version == 4, "invalid GPT disk GUID")
    data_id = _partition_id(disk, 0x80)
    data_end = (size // MIB - 1) * MIB
    for index, (kind, part_id, start, end, name) in enumerate((
        (ESP_TYPE, _partition_id(disk, 0x40), ESP_OFFSET, DATA_OFFSET, "Nixith Boot"),
        (DATA_TYPE, data_id, DATA_OFFSET, data_end, "Nixith Data"),
    )):
        entry = table[index * 128:(index + 1) * 128]
        _require(entry[:32] == kind.bytes_le + part_id.bytes_le,
                 f"wrong {name} partition GUID")
        _require(struct.unpack_from("<QQQ", entry, 32) == (start // SECTOR, end // SECTOR - 1, 0)
                 and entry[56:] == name.encode("utf-16le").ljust(72, b"\0"),
                 f"wrong {name} partition geometry, attributes or name")
    _require(not any(table[256:]), "unexpected GPT partitions")
    return disk, data_id


def _check_data(fd, data_id, clean):
    sb = _read(fd, 120, DATA_OFFSET + 1024)
    _require(sb[56:58] == b"\x53\xef" and sb[104:120] == data_id.bytes,
             "invalid ext4 signature or UUID")
    if clean:
        state = struct.unpack_from("<H", sb, 58)[0]
        incompatible, readonly = struct.unpack_from("<II", sb, 96)
        # A clean unmount leaves neither journal recovery nor orphan cleanup pending.
        _require(state == 1 and not (incompatible & 0x4 or readonly & 0x10000),
                 "ext4 data filesystem is dirty")


def _check_efi(fd, disk, expected_efi):
    with tempfile.TemporaryDirectory(prefix="nx-installed-", dir="/dev/shm") as directory:
        work = Path(directory)
        esp = work / "esp.img"
        app = work / "BOOTX64.EFI"
        chunk = 4 * MIB
        with esp.open("xb") as output:
            for offset in range(ESP_OFFSET, DATA_OFFSET, chunk):
                output.write(_read(fd, min(chunk, DATA_OFFSET - offset), offset))
        result = subprocess.run(
            ["mcopy", "-i", esp, "::/EFI/BOOT/BOOTX64.EFI", app],
            cwd=work, capture_output=True, timeout=30,
        )
        _require(result.returncode == 0 and app.is_file(),
                 "could not read EFI/BOOT/BOOTX64.EFI from the FAT partition")
        _require(2 <= app.stat().st_size <= 112 * MIB, "invalid installed EFI file size")
        with app.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            marker = data.find(MARKER)
            _require(data[:2] == b"MZ" and marker >= 0 and data.find(MARKER, marker + 1) == -1,
                     "invalid installed EFI executable or ambiguous nixith.id")
            start = marker + len(MARKER)
            end = start + len(TEMPLATE_ID)
            _require(data[start:end] == disk.hex.encode("ascii"), "EFI nixith.id differs from GPT")
            with memoryview(data) as view:
                digest = hashlib.sha256(view[:start])
                digest.update(TEMPLATE_ID)
                digest.update(view[end:])
            _require(digest.hexdigest() == expected_efi, "installed EFI differs from its template")


def verify(fd: int, expected_efi: str, *, clean: bool = True) -> str:
    """Check a stopped guest's bounded memfd and return its lowercase disk ID."""
    _require(type(fd) is int and fd >= 0, "anonymous guest disk descriptor required")
    _require(isinstance(expected_efi, str) and re.fullmatch("[0-9a-f]{64}", expected_efi),
             "expected the system template SHA-256 digest")
    source = os.dup(fd)
    try:
        info = os.fstat(source)
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 0
                 and os.readlink(f"/proc/self/fd/{source}") == "/memfd:nx-install-test (deleted)"
                 and fcntl.fcntl(source, fcntl.F_GET_SEALS) == SEALS,
                 "anonymous guest disk with size seals required")
        disk, data_id = _gpt(source, info.st_size)
        _check_data(source, data_id, clean)
        _check_efi(source, disk, expected_efi)
        return disk.hex
    finally:
        os.close(source)
