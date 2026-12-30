#!/usr/bin/env python3
"""Check the ISO9660/El Torito layout of a NixithOS Next installer image."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import uuid
import zlib

SECTOR = 2048
ISO_SIZE = 128 << 20
DISK_NAME = "disk.raw"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def read_at(stream, offset, size):
    stream.seek(offset)
    data = stream.read(size)
    require(len(data) == size, f"short read at byte offset {offset}")
    return data


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1 << 20):
            sha.update(block)
    return sha.hexdigest()


def iso_descriptor(stream, lba, kind):
    descriptor = read_at(stream, lba * SECTOR, SECTOR)
    require(descriptor[0] == kind and descriptor[1:6] == b"CD001" and descriptor[6] == 1,
            f"invalid ISO9660 volume descriptor at sector {lba}")
    return descriptor


def directory_entries(stream, extent, size):
    data = read_at(stream, extent * SECTOR, size)
    entries = {}
    cursor = 0
    while cursor < len(data):
        length = data[cursor]
        if length == 0:
            cursor = ((cursor // SECTOR) + 1) * SECTOR
            continue
        require(length >= 34 and cursor + length <= len(data), "invalid ISO9660 directory record")
        record = data[cursor:cursor + length]
        name_length = record[32]
        require(33 + name_length <= length, "truncated ISO9660 file identifier")
        name = record[33:33 + name_length]
        file_extent = struct.unpack_from("<I", record, 2)[0]
        file_size = struct.unpack_from("<I", record, 10)[0]
        if name not in (b"\0", b"\1"):
            key = name.decode("ascii", errors="strict")
            require(key not in entries, f"duplicate root entry {key}")
            entries[key] = (file_extent, file_size, record[25])
        cursor += length
    return entries


def check_gpt(stream, source_size):
    require(source_size == ISO_SIZE, "source installer disk must be exactly 128 MiB")
    require(read_at(stream, 510, 2) == b"\x55\xaa", "missing protective MBR signature")
    mbr = read_at(stream, 0, 512)
    require(mbr[446 + 4] == 0xee and struct.unpack_from("<I", mbr, 446 + 8)[0] == 1,
            "missing protective GPT partition")
    last = source_size // 512 - 1
    primary = read_at(stream, 512, 512)
    backup = read_at(stream, last * 512, 512)
    for here, other, header in ((1, last, primary), (last, 1, backup)):
        require(header[:8] == b"EFI PART", f"missing GPT header at LBA {here}")
        revision, size, crc = struct.unpack_from("<III", header, 8)
        require(revision == 0x10000 and 92 <= size <= 512, f"invalid GPT header at LBA {here}")
        checked = bytearray(header[:size])
        checked[16:20] = bytes(4)
        require(zlib.crc32(checked) == crc, f"GPT header CRC mismatch at LBA {here}")
        current, alternate = struct.unpack_from("<QQ", header, 24)
        require((current, alternate) == (here, other), f"invalid GPT locations at LBA {here}")
    table_lba, entry_count, entry_size, table_crc = struct.unpack_from("<QIII", primary, 72)
    require(entry_count == 128 and entry_size == 128 and table_lba == 2,
            "invalid primary GPT partition table geometry")
    table = read_at(stream, table_lba * 512, entry_count * entry_size)
    require(zlib.crc32(table) == table_crc, "primary GPT partition table CRC mismatch")
    esp = table[:entry_size]
    require(esp[:16] == uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b").bytes_le,
            "first GPT partition is not an EFI System Partition")
    first_lba, last_lba = struct.unpack_from("<QQ", esp, 32)
    require((first_lba, last_lba) == (2048, 2048 + 126 * 2048 - 1),
            "FAT32 ESP must start at 1 MiB and span 126 MiB")
    require(primary[:16] == backup[:16] and primary[40:72] == backup[40:72]
            and primary[80:92] == backup[80:92], "primary and backup GPT headers disagree")
    mirror = struct.unpack_from("<Q", backup, 72)[0]
    require(mirror == last - 32 and read_at(stream, mirror * 512, len(table)) == table,
            "backup GPT table differs")


def check_iso(iso_path, media_dir, *, diagnostic=False):
    source = media_dir / DISK_NAME
    manifest_path = media_dir / "manifest.json"
    efi_source = media_dir / "BOOTX64.EFI"
    require(source.is_file() and manifest_path.is_file() and efi_source.is_file(),
            "MEDIA_DIR needs disk.raw, manifest.json and BOOTX64.EFI")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    require(manifest.get("version") == "7.4.0" and manifest.get("system") == "x86_64-linux",
            "expected the Linux 7.4.0 x86_64 installer manifest")
    require(manifest.get("role") == ("diagnostic" if diagnostic else "install"), "wrong source role")
    expected_efi = manifest.get("sha256", {}).get("BOOTX64.EFI")
    require(isinstance(expected_efi, str) and len(expected_efi) == 64,
            "installer manifest has no BOOTX64.EFI SHA-256")
    require(digest(efi_source) == expected_efi, "source BOOTX64.EFI differs from manifest")
    require(iso_path.stat().st_size == ISO_SIZE, "ISO must be exactly 128 MiB")
    require(source.stat().st_size == ISO_SIZE, "source installer disk must be exactly 128 MiB")

    require(digest(source) == manifest["sha256"][DISK_NAME], "original disk differs from manifest")
    with iso_path.open("rb") as iso, source.open("rb") as raw:
        pvd = iso_descriptor(iso, 16, 1)
        label = b"NIXITH_CHECK_74" if diagnostic else b"NIXITH_NEXT_74"
        require(pvd[40:72].rstrip() == label, "wrong ISO volume label")
        blocks = ISO_SIZE // SECTOR
        require(pvd[80:88] == struct.pack("<I", blocks) + struct.pack(">I", blocks)
                and pvd[128:132] == struct.pack("<H", SECTOR) + struct.pack(">H", SECTOR),
                "ISO volume length or block size differs")
        boot = iso_descriptor(iso, 17, 0)
        iso_descriptor(iso, 18, 255)
        require(boot[7:39].rstrip(b" \0") == b"EL TORITO SPECIFICATION",
                "sector 17 is not an El Torito Boot Record")
        catalog_lba = struct.unpack_from("<I", boot, 71)[0]
        catalog = read_at(iso, catalog_lba * SECTOR, SECTOR)
        validation = catalog[:32]
        require(validation[0] == 1 and validation[1] == 0xef,
                "El Torito validation entry must declare x86_64 UEFI platform 0xef")
        require(validation[30:32] == b"\x55\xaa", "invalid El Torito validation key")
        require(sum(struct.unpack("<16H", validation)) & 0xffff == 0,
                "El Torito validation checksum is not zero")
        initial = catalog[32:64]
        require(initial[0] == 0x88 and initial[1] == 0,
                "El Torito initial entry must be bootable with no emulation")
        require(struct.unpack_from("<H", initial, 6)[0] == 0
                and struct.unpack_from("<I", initial, 8)[0] == 512,
                "expected extended UEFI image from optical sector 512")

        root_len = pvd[156]
        require(root_len >= 34, "missing ISO9660 root directory record")
        root_record = pvd[156:156 + root_len]
        root_extent = struct.unpack_from("<I", root_record, 2)[0]
        root_size = struct.unpack_from("<I", root_record, 10)[0]
        require(root_record[33:34] == b"\0", "invalid ISO9660 root directory")
        require(root_size == SECTOR and root_extent == 21, "unexpected ISO root extent")
        entries = directory_entries(iso, root_extent, root_size)
        require(entries.get("GPTTAIL.BIN;1") == (blocks - 9, 9 * SECTOR, 1),
                "expected the hidden GPT tail to end at the volume boundary")
        for required in ("EFI.IMG;1", "BOOT.CAT;1", "README.TXT;1"):
            require(required in entries, f"ISO root is missing {required}")
        esp_extent, esp_size, _ = entries["EFI.IMG;1"]
        require(esp_extent == 512 and esp_size == 126 * (1 << 20),
                "EFI.IMG;1 must contain the 126 MiB ESP at RBA 512")
        cat_extent, cat_size, _ = entries["BOOT.CAT;1"]
        require(cat_extent == catalog_lba and cat_size >= 64,
                "BOOT.CAT;1 does not point to the El Torito catalog")
        for name, (extent, size, _) in entries.items():
            require(extent * SECTOR + size <= ISO_SIZE, f"{name} extends past end of ISO")

        # ISO descriptors and catalog occupy otherwise unused disk sectors 16..23.
        # Every byte outside those eight sectors must remain identical to disk.raw.
        hole_start, hole_end = 16 * SECTOR, 24 * SECTOR
        cursor = 0
        while cursor < ISO_SIZE:
            end = min(cursor + (1 << 20), ISO_SIZE)
            if end <= hole_start or cursor >= hole_end:
                require(read_at(iso, cursor, end - cursor) == read_at(raw, cursor, end - cursor),
                        f"ISO differs from disk.raw at byte offset {cursor}")
            else:
                if cursor < hole_start:
                    count = hole_start - cursor
                    require(read_at(iso, cursor, count) == read_at(raw, cursor, count),
                            f"ISO differs from disk.raw at byte offset {cursor}")
                if end > hole_end:
                    start = hole_end
                    require(read_at(iso, start, end - start) == read_at(raw, start, end - start),
                            f"ISO differs from disk.raw at byte offset {start}")
            cursor = end
        check_gpt(iso, source.stat().st_size)

    with tempfile.TemporaryDirectory(prefix="nx-iso-layout-") as temp:
        extracted = Path(temp) / "BOOTX64.EFI"
        result = subprocess.run(
            ["mcopy", "-i", f"{iso_path}@@1048576", "::/EFI/BOOT/BOOTX64.EFI", str(extracted)],
            capture_output=True, timeout=30,
        )
        require(result.returncode == 0 and extracted.is_file(),
                "could not extract BOOTX64.EFI from the FAT32 ESP with mcopy")
        require(digest(extracted) == expected_efi,
                "EFI/BOOT/BOOTX64.EFI extracted from ESP differs from manifest")
        require(digest(extracted) == digest(efi_source),
                "EFI/BOOT/BOOTX64.EFI extracted from ESP differs from source file")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ISO_FILE", type=Path, help="built 128 MiB ISO image")
    parser.add_argument("MEDIA_DIR", type=Path,
                        help="source media directory containing disk.raw and manifest.json")
    parser.add_argument("--diagnostic", action="store_true")
    args = parser.parse_args()
    require(args.ISO_FILE.is_file(), "ISO_FILE must be a regular file")
    check_iso(args.ISO_FILE, args.MEDIA_DIR, diagnostic=args.diagnostic)
    print("PASS ISO9660 El Torito UEFI layout, preserved GPT and FAT32 ESP")


if __name__ == "__main__":
    main()
