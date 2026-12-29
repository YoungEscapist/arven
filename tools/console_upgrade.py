"""Copy a previous console VM to the new EFI template. Never mount or boot a user disk."""
from contextlib import ExitStack
import gzip
import hashlib
import io
import mmap
import os
from pathlib import Path
import stat
import tarfile
import tempfile
import uuid
import zipfile

import console_kit as kit
import console_runtime as console
import console_saved as saved
import console_tty
import personal
import uefi_runtime as vm


# Only the two reviewed transitions with the same home, account, profile and
# package formats are supported. A custom build needs its own compatibility test.
PREVIOUS = {
    "tty-vms": dict(offset=1605833, sha256="b71b6f441c1030afe09444766fa08cb3de89d3da01b15d5025870fea7ffc2827"),
    "console-vms": dict(offset=1605823, sha256="2d3c4aa865f8a9714a7ebc113352c2100a896f6bde42d05c5b8bdcf782868c2f"),
}
MEDIA = {
    "tty-vms": "30ca567733008fea4481406d2cd6b2634c2665f4cbf6d68ee45ccc0f3002850f",
    "console-vms": "044fbcf7626bfbd031ce75bc466389134ca14b6bb967339230a3ef4e26e5b2eb",
}
ESP = 128 << 20
MARKER = b"0123456789abcdef0123456789abcdef"


def medium(build, group, stack):
    if group == "console-vms":
        return console.verified(build / "installer-7.4", stack, "install")
    # Read only the disk member. No program from the supplied archive runs.
    try:
        with vm.regular(build / kit.PROGRAM, kit.SIZE) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != kit.SHA:
                raise ValueError("unexpected terminal installer build")
            stream.seek(0)
            with zipfile.ZipFile(stream) as archive:
                hashes, details = console_tty.inspect(archive)
                with archive.open(vm.DISK) as data:
                    return vm.copy_stream(data, vm.DISK, hashes[vm.DISK], stack), details
    except zipfile.BadZipFile as error:
        raise ValueError("invalid terminal installer") from error


def copy_template(raw, disk, template):
    """Read the fixed GRUB tar and newc payload from an already pinned installer."""
    start = raw.find(b"INITRD" + bytes(94))
    if start < 0:
        raise ValueError("no installer initrd")
    try:
        entry = tarfile.TarInfo.frombuf(raw[start:start+512], "ascii", "strict")
    except tarfile.HeaderError as error:
        raise ValueError("invalid installer tar header") from error
    if entry.name != "INITRD" or not entry.isfile() or not 0 < entry.size <= 96 << 20:
        raise ValueError("invalid installer initrd")
    start += 512
    # Parse this one newc file in memory. Do not follow links or unpack any
    # pathname from the installer or from the previous guest on the host.
    with gzip.GzipFile(fileobj=io.BytesIO(raw[start:start+entry.size]), mode="rb") as layer:
        while layer.tell() < 192 << 20:
            h = layer.read(110)
            if len(h) != 110 or not h.startswith(b"070701"):
                break
            mode, size, namesize = (int(h[i:i+8], 16) for i in (14, 54, 94))
            if not 0 < namesize <= 4096 or size > ESP:
                break
            name = layer.read(namesize)
            layer.read(-layer.tell() % 4)
            if name == b"TRAILER!!!\0":
                break
            if name != b"etc/nixith/esp.img\0":
                layer.seek((size + 3) & ~3, io.SEEK_CUR)
                continue
            if not stat.S_ISREG(mode) or size != ESP:
                break
            offset = template["offset"]
            with mmap.mmap(disk, ESP, offset=vm.OFFSET) as part:
                for pos in range(0, ESP, saved.BLOCK):
                    chunk = layer.read(saved.BLOCK)
                    if len(chunk) != saved.BLOCK:
                        raise ValueError("incomplete boot image")
                    part[pos:pos+len(chunk)] = chunk
                if hashlib.sha256(part).hexdigest() != template["sha256"] or part[offset:offset+32] != MARKER:
                    raise ValueError("unexpected boot template")
                ident = uuid.UUID(bytes_le=os.pread(disk, 16, 512 + 56))
                part[offset:offset+32] = ident.hex.encode("ascii")
            return
    raise ValueError("no compatible boot template in installer")


def replace_boot(build, group, disk):
    with ExitStack() as stack:
        fd, details = medium(build, group, stack)
        with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as raw:
            if hashlib.sha256(raw).hexdigest() != MEDIA[group]:
                raise ValueError("this installer is not a reviewed upgrade target")
            template = details["esp"]
            copy_template(raw, disk, template)
    saved.clean(disk, template)
    return template


def verify_copy(target, disk, template):
    # Reopen the compressed file exactly as the launcher would. All frames,
    # including empty ones, must reproduce the guest before publication.
    with ExitStack() as stack:
        restored = console.new_disk(stack)
        if saved.restore(target, restored, template) is None:
            raise ValueError("the temporary VM snapshot is missing")
        with mmap.mmap(disk, 0, access=mmap.ACCESS_READ) as a, mmap.mmap(restored, 0, access=mmap.ACCESS_READ) as b:
            if hashlib.sha256(a).digest() != hashlib.sha256(b).digest():
                raise ValueError("the temporary VM failed readback")


def upgrade(build, old, new, *, serial, check):
    if not os.getuid() or not os.geteuid():
        raise ValueError("upgrade a private VM as a normal user")
    saved.name_check(old)
    saved.name_check(new)
    if old == new:
        raise ValueError("choose a new VM name to preserve the original disk")
    group = "tty-vms" if serial else "console-vms"
    with ExitStack() as stack:
        base = stack.enter_context(personal.directory(build))
        parent = saved.private_dir(stack, base, group, False)
        folder = stack.enter_context(saved.directory(build, old, create=False, group=group))

        def same_folder():
            if not os.path.samestat(os.stat(old, dir_fd=parent, follow_symlinks=False), os.fstat(folder)):
                raise ValueError("source VM directory changed")

        same_folder()
        try:
            os.stat(new, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise ValueError("the new VM name is already in use")
        disk = console.new_disk(stack)
        previous = saved.restore(folder, disk, PREVIOUS[group])
        if previous is None:
            raise ValueError("the original VM has no saved installation")
        template = replace_boot(build, group, disk)
        if check:
            same_folder()
            if saved.current(folder) != previous:
                raise ValueError("source VM changed during the check")
            print(f"Verified upgrade {old} -> {new}. No VM written.")
            return 0
        pinned = Path(f"/proc/self/fd/{parent}")
        with tempfile.TemporaryDirectory(prefix=".upgrade-", dir=pinned) as stage:
            with personal.directory(stage) as target:
                saved.save(target, disk, template, None)
                verify_copy(target, disk, template)
            same_folder()
            if saved.current(folder) != previous:
                raise ValueError("source VM changed during upgrade")
            personal.publish(stage, pinned / new)
            os.fsync(parent)
    tty = " --tty" if serial else ""
    print(f"Original VM {old} preserved. Start the copy with ./preview installer{tty} --vm {new}")
    return 0
