#!/usr/bin/env python3
"""Check the live System installer’s read-only storage overview in QEMU."""
from contextlib import ExitStack
import os
import re
import struct

import console_text
import installer_guest
from vm_console_install import Console, SIZE, blank, efi, entry, font, machine, require, shutdown
from vm_console_refuse import devices, digest
import console_iso as iso


DISKS = (
    ("dirty", "Candidate", "Кандидат"),
    ("blank", "Candidate", "Кандидат"),
    ("short", "Too small", "Малый объём"),
    ("readonly", "Read only", "Только чтение"),
    ("partitioned", "Has partitions", "Есть разделы"),
    ("native4k", "Not 512 B", "Не 512 Б"),
)
WELCOME = ("Start installation", "Начать установку")
OVERVIEW = ("Storage overview", "Обзор дисков")


def rows(screen):
    return {name: " ".join(columns.split()) for name, columns in
            re.findall(r"^\s*(/dev/vd[a-z]+)[ \t]+([^\n]+)$", screen, re.MULTILINE)}


def check_overview(c, localize, language):
    title = localize(OVERVIEW[language])
    note = ("Contents not checked", "Содержимое не проверялось")[language]
    screen = c.wait(localize(note))
    require(title in screen, f"missing overview title {title!r}")
    expected = {}
    for letter, (case, en, ru) in zip("abcdef", DISKS, strict=True):
        capacity = 511 if case == "short" else 512
        reason = localize((en, ru)[language])
        expected[f"/dev/vd{letter}"] = f"VirtIO {capacity} MiB {reason}"
    if "/dev/vdf" not in rows(screen):
        # The USB boot medium can occupy one of the visible slots on a small console.
        c.monitor.key("end")
        detail = ("The installer requires a logical sector size of 512 bytes.",
                  "Нужен логический сектор размером 512 байт.")[language]
        screen = c.wait(localize(detail))
    actual = rows(screen)
    require(actual == expected, f"wrong overview rows: expected {expected!r}, saw {actual!r}")
    require("F5" in screen and "Esc" in screen, "overview shortcuts missing")


def overview(c, args):
    require(installer_guest.start(c, args, english=False), "expected the graphical System installer")
    aliases = {}
    c.font = console_text.load_installer_font(aliases=aliases)
    translation = str.maketrans(aliases)

    def localize(text):
        return text.translate(translation)

    welcome = c.text()
    first = 0 if WELCOME[0] in welcome else 1
    require(localize(WELCOME[first]) in welcome, "welcome language is unclear")
    c.monitor.key("f3")
    for language in (first, 1 - first):
        check_overview(c, localize, language)
        c.snapshot(("inventory-en", "inventory-ru")[language])
        if language == first:
            c.monitor.key("tab")

    c.monitor.key("f5")
    c.wait(localize(("Scan 2", "Поиск 2")[1 - first]))
    check_overview(c, localize, 1 - first)
    c.monitor.key("esc")
    c.wait(localize(WELCOME[1 - first]))
    installer_guest.keys(c, "end ret")
    shutdown(c)


def run(work, args):
    glyphs = font(work, args.font)
    with ExitStack() as stack:
        if (args.directory / "BUILD.json").exists():
            medium, _ = iso.read_image(args.directory, stack, iso.WORKSTATION)
        else:
            medium = efi.load(args.directory, stack, "install")
        disks = {name: blank(stack, SIZE - 512 if name == "short" else SIZE)
                 for name, _, _ in DISKS}
        require(os.pwrite(disks["dirty"], b"\x01", SIZE - 1) == 1, "failed to seed dirty media")
        primary = bytes(4) + b"\x83" + bytes(3) + struct.pack("<II", 2048, 4096)
        require(os.pwrite(disks["partitioned"], primary + bytes(48) + b"\x55\xaa", 446) == 66,
                "failed to seed MBR")
        media = {**disks, "boot": medium}
        before = {name: digest(fd) for name, fd in media.items()}
        with machine(work, args.firmware, medium=medium, target=devices(disks),
                     tcg=args.tcg) as (proc, mon):
            overview(Console(proc, mon, glyphs, work), args)
        changed = [name for name, fd in media.items() if digest(fd) != before[name]]
        require(not changed, f"media changed after the overview: {changed}")
        print("PASS bilingual storage overview, refresh and return, all seven media byte-identical")


if __name__ == "__main__":
    entry(__doc__, run)
