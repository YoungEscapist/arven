"""Read the installed demo user's Nith draft from a stopped VM, without mounting it."""
from contextlib import ExitStack
import fcntl
import os
import re
import shutil
import subprocess as sp

import console_runtime as console
import console_saved as saved
import console_upgrade
import home_store
import home_vm
import personal


# Only the fixed 512 MiB preview layout accepted by saved.restore is supported.
DATA_START = 129 << 20
DATA_END = console.TARGET - (1 << 20)
GUEST_PATH = "/user/home/profile.nith"


def filesystem(stack, disk):
    """Expose just the ext4 partition to e2fsprogs, as a sealed anonymous file."""
    console.anonymous(disk, "nx-console-preview", console.TARGET, console.BOUNDS)
    fd = os.memfd_create("nx-config-ext4", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    os.ftruncate(fd, DATA_END - DATA_START)
    for pos in range(DATA_START, DATA_END, saved.BLOCK):
        part = os.pread(disk, saved.BLOCK, pos)
        if len(part) != saved.BLOCK:
            raise OSError("incomplete VM data partition")
        if part != saved.ZERO and os.pwrite(fd, part, pos - DATA_START) != saved.BLOCK:
            raise OSError("incomplete data partition copy")
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, console.BOUNDS | fcntl.F_SEAL_WRITE)
    return fd


def debugfs(fs, request, limit):
    """No shell, writable filesystem, request file, pager or guest-generated commands."""
    program = shutil.which("debugfs")
    if not program:
        raise ValueError("install debugfs from e2fsprogs to copy an installed profile")
    with ExitStack() as stack:
        def bounded(cap):
            fd = os.memfd_create("nx-config-read", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
            stack.callback(os.close, fd)
            os.ftruncate(fd, cap + 1)
            fcntl.fcntl(fd, fcntl.F_ADD_SEALS, console.BOUNDS)
            return fd
        out, err = bounded(limit), bounded(4096)
        result = sp.run([os.path.abspath(program), "-R", request, f"/proc/self/fd/{fs}"],
                        cwd="/", env={"LC_ALL": "C", "PATH": ""}, pass_fds=(fs,),
                        stdin=sp.DEVNULL, stdout=out, stderr=err, timeout=15)
        # debugfs can exit zero on a lookup error. Accept the version banner
        # only and keep untrusted filesystem diagnostics off the terminal.
        diagnostics = os.pread(err, os.lseek(err, 0, os.SEEK_CUR), 0)
        length = os.lseek(out, 0, os.SEEK_CUR)
        if (result.returncode or length > limit or
                not re.fullmatch(rb"debugfs [0-9][ -~]*\n", diagnostics)):
            raise ValueError("cannot read profile.nith from this VM, log in once and shut down with off")
        return os.pread(out, length, 0)


def read_profile(fs):
    for path, kind, owner in (("/user", b"directory", 0), ("/user/home", b"directory", 1000),
                              (GUEST_PATH, b"regular", 1000)):
        info = debugfs(fs, "stat " + path, 128 << 10)
        head = re.match(rb"Inode: +(\d+) +Type: +(\w+) +Mode: +([0-7]+) +Flags: ", info)
        record = re.search(rb"^User: +(\d+) +Group: +\d+ +(?:Project: +\d+ +)?Size: +(\d+)$", info, re.M)
        if (not head or not record or head[2] != kind or int(record[1]) != owner
                or int(head[3], 8) & 0o022):
            raise ValueError("expected real user directories and a regular demo-owned profile.nith")
        if kind == b"regular":
            size = int(record[2])
            if not 0 < size <= personal.MAX or not re.search(rb"^Links: +1 ", info, re.M):
                raise ValueError("expected a regular profile.nith without extra links up to 2 MiB")
            # The entire partition is sealed. Read the inode we just checked.
            data = debugfs(fs, f"cat <{int(head[1])}>", size)
            if len(data) != size:
                raise ValueError("incomplete profile.nith")
            home_vm._draft_text(data)
            if any(ch not in "\t\n" and not ch.isprintable() for ch in data.decode().replace("\r\n", "\n")):
                raise ValueError("refusing terminal controls in profile.nith")
            return data
    raise ValueError("missing profile.nith")


def save_config(build, name, output, *, serial, optical=False):
    if not os.getuid() or not os.geteuid():
        raise ValueError("copy a private VM profile as a normal user")
    group = "tty-vms" if serial else "console-vms"
    with ExitStack() as stack:
        folder = stack.enter_context(saved.directory(build, name, create=False, group=group))
        dst, parent = stack.enter_context(home_vm._draft_location(output))
        if any(dst.is_relative_to(build / subdir) for subdir in
               ("tty-vms", "console-vms", "console-alpha-7.4", "console-rc1", "console-iso-7.4")):
            raise ValueError("save your draft outside VM and distribution directories")
        disk = console.new_disk(stack)
        with ExitStack() as stick:
            if optical:
                import console_iso
                _, details = console_iso.read_image(build / "console-iso-7.4", stick)
            else:
                _, details = console_upgrade.medium(build, group, stick)
        original = saved.restore(folder, disk, details["esp"])
        if original is None:
            raise ValueError(f"no installation saved for VM {name}")

        def unchanged():
            if (saved.current(folder) != original or
                    not os.path.samestat((build / group / name).lstat(), os.fstat(folder))):
                raise ValueError("VM changed during profile export")

        data = read_profile(filesystem(stack, disk))
        home_store.publish_config(parent, dst, data, unchanged)
    print(f"Saved /home/demo/profile.nith from {name} ({len(data)} bytes) to {dst}")
    return 0
