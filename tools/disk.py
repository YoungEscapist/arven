#!/usr/bin/env python3
"""Build a new, regular BIOS VM image with two Nixith generations."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess as sp
import tempfile

if __package__:
    from .image import kernel_version, sha
else:
    from image import kernel_version, sha

SECTOR = 512
OFFSET = 1 << 20
DISK_SIZE = 256 << 20
BLOCK = 4096
MENU = """\
serial --unit=0 --speed=115200
terminal_input serial
terminal_output serial
set root=(hd0,msdos1)
set confirmed=A
set trial=none
if load_env confirmed trial; then
    echo NIXITH-ENV confirmed=$confirmed trial=$trial
else
    echo NIXITH-ENV-FAILED
    set confirmed=A
    set trial=none
fi
set default=active
set timeout=2
set selected=A
if [ "$confirmed" = B ]; then
    set selected=B
fi
if [ "$trial" = B ]; then
    set trial=none
    if save_env trial; then
        set selected=B
        echo NIXITH-TRIAL-CONSUMED
    else
        echo NIXITH-TRIAL-WRITE-FAILED
    fi
fi
export selected
function start_slot {
    echo NIXITH-BOOT $1
    linux /$1/bzImage console=ttyS0,115200 quiet panic=1 rdinit=/init nixith.test=1 nixith.slot=$1
    initrd /$1/initrd
    boot
}
function confirm_slot {
    set confirmed=$1
    set trial=none
    if save_env confirmed trial; then
        echo NIXITH-CONFIRMED $1
        start_slot $1
    else
        echo NIXITH-CONFIRM-WRITE-FAILED
    fi
}
echo NIXITH-MENU
menuentry 'Boot selected generation' --id active {
    start_slot $selected
}
menuentry 'Confirm A and boot [a]' --hotkey=a {
    confirm_slot A
}
menuentry 'Confirm B and boot [b]' --hotkey=b {
    confirm_slot B
}
"""


def _grub(directory):
    tool = shutil.which("grub-mkimage")
    if tool is None:
        raise FileNotFoundError("put the GRUB BIOS tools on PATH")
    modules = Path(os.environ.get("GRUB_MODULES",
                                  Path(tool).resolve().parents[1] / "lib/grub/i386-pc"))
    stage = directory / "core.img"
    sp.run([tool, "-d", modules, "-O", "i386-pc", "-p", "(hd0,msdos1)/grub",
            "-o", stage, "biosdisk", "part_msdos", "ext2", "normal", "linux",
            "configfile", "loadenv", "serial", "terminal", "test", "echo", "boot"],
           check=True, timeout=30)
    mbr = bytearray((modules / "boot.img").read_bytes())
    core = stage.read_bytes()
    # Stock GRUB BIOS outputs already address a contiguous core at LBA 1.
    # Refuse another layout instead of patching an unknown loader.
    if len(mbr) != SECTOR or mbr[510:] != b"\x55\xaa" or not SECTOR < len(core) <= OFFSET - SECTOR:
        raise ValueError("unexpected GRUB BIOS image size or boot signature")
    sectors = (len(core) + SECTOR - 1) // SECTOR
    if (struct.unpack_from("<Q", mbr, 0x5C)[0] != 1
            or struct.unpack_from("<QHH", core, SECTOR - 12) != (2, sectors - 1, 0x820)):
        raise ValueError("expected contiguous GRUB BIOS core at sector one")
    # Single active Linux partition. The loader uses its LBA fields.
    mbr[446:510] = b"\0" * 64
    struct.pack_into("<B3sB3sII", mbr, 446, 0x80, b"\x20\x21\x00", 0x83, b"\xfe\xff\xff",
                     OFFSET // SECTOR, (DISK_SIZE - OFFSET) // SECTOR)
    return mbr, core


def _stage(directory, destination):
    if not stat.S_ISDIR(directory.lstat().st_mode):
        raise ValueError(f"expected a generation directory: {directory}")
    destination.mkdir()
    for name in ("generation.json", "bzImage", "initrd", "nit.lock"):
        path = directory / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > DISK_SIZE - OFFSET:
            raise ValueError(f"expected a regular generation file: {path}")
        shutil.copyfile(path, destination / name)
    meta = json.loads((destination / "generation.json").read_text())
    if meta["format"] != "nixith-generation-1" or kernel_version(destination / "bzImage") != meta["kernel"]:
        raise ValueError("generation does not match the Linux 7.4 kernel")
    for name, digest in (("bzImage", meta["objects"]["kernel"]),
                         ("initrd", meta["initrd"]), ("nit.lock", meta["lock"])):
        if sha(destination / name) != digest:
            raise ValueError(f"generation hash mismatch: {directory / name}")


def build(stable: Path, candidate: Path, output: Path, *, trial=False):
    """Publish a new VM disk without opening any caller-supplied output file."""
    if os.path.lexists(output):
        raise FileExistsError(f"refusing existing path: {output}")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        directory = Path(tmp)
        tree = directory / "tree"
        grub = tree / "grub"
        grub.mkdir(parents=True)
        _stage(stable, tree / "A")
        _stage(candidate, tree / "B")
        (grub / "grub.cfg").write_text(MENU)
        env = grub / "grubenv"
        sp.run(["grub-editenv", env, "create"], check=True, timeout=10)
        sp.run(["grub-editenv", env, "set", "confirmed=A",
                "trial=B" if trial else "trial=none"], check=True, timeout=10)
        mbr, core = _grub(directory)
        raw = directory / "disk.raw"
        with raw.open("xb") as stream:
            raw.chmod(0o600)
            stream.write(mbr)
            stream.write(core)
            stream.truncate(DISK_SIZE)
        # mke2fs sees only the private temporary regular file. Its -d option
        # populates the ext2 filesystem directly, without mounting it.
        sp.run(["mke2fs", "-q", "-t", "ext2", "-b", str(BLOCK), "-m", "0",
                "-L", "NIXITH", "-d", tree, "-E", f"offset={OFFSET},nodiscard",
                raw, str((DISK_SIZE - OFFSET) // BLOCK)], check=True, timeout=90)
        with raw.open("rb") as stream:
            if raw.stat().st_size != DISK_SIZE or stream.read(SECTOR) != mbr:
                raise ValueError("unexpected BIOS disk layout")
            os.fsync(stream.fileno())
        # Link fails atomically on existing files, including dangling links.
        os.link(raw, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stable", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trial", action="store_true", help="boot B once before returning to A")
    args = parser.parse_args()
    build(args.stable, args.candidate, args.output, trial=args.trial)
    print(f"{args.output}: {DISK_SIZE // (1 << 20)} MiB, confirmed=A, trial={'B' if args.trial else 'none'}")
