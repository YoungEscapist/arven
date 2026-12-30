"""The fixed-size anonymous ext4 medium of the mixed profile reboot test."""
import fcntl
import os
import select
import signal
import stat
import subprocess as sp
import time

import image

SIZE = 256 << 20
SEALS = fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
PHASES = ("seed", "resume", "recover", "damage", "rollback")
CHECKPOINTS = ("packages", "graph", "services", "commit")
CUTS = tuple("cut-" + step for step in CHECKPOINTS)
RESTARTS = tuple("after-" + step for step in CHECKPOINTS)
LABEL = "nixith-source-volatile"


def allocate(stack):
    fd = os.memfd_create(LABEL, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    os.ftruncate(fd, SIZE)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, SEALS)
    return fd


def check(fd):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink or info.st_size != SIZE or
            os.readlink(f"/proc/self/fd/{fd}") != f"/memfd:{LABEL} (deleted)" or
            fcntl.fcntl(fd, fcntl.F_GET_SEALS) != SEALS):
        raise ValueError("only the anonymous mixed profile test disk is supported")


def duplicate(stack, fd):
    check(fd)
    copy = allocate(stack)
    # Copy an unmounted disk while no QEMU process holds it.
    offset = 0
    while offset < SIZE:
        chunk = os.pread(fd, min(SIZE - offset, 1 << 20), offset)
        if not chunk:
            raise OSError("short read of anonymous medium")
        if chunk.count(0) != len(chunk) and os.pwrite(copy, chunk, offset) != len(chunk):
            raise OSError("short write to anonymous medium")
        offset += len(chunk)
    return copy


def check_ext4(fd, *, recovery=False):
    check(fd)
    # Primary ext4 superblock. Inspect it only with QEMU stopped.
    sb = os.pread(fd, 1024, 1024)
    if (len(sb) != 1024 or sb[0x38:0x3A] != b"\x53\xef" or
            sb[0x78:0x88].rstrip(b"\0") != b"NIXITH-MIXED" or
            bool(int.from_bytes(sb[0x60:0x64], "little") & 0x4) != recovery):
        raise ValueError(f"unexpected test ext4 volume or journal state (recovery={recovery})")


def attach(cmd, fds, kernel, reboot):
    fd, phase, digest = reboot
    check(fd)
    if phase not in PHASES + CUTS + RESTARTS or fd in fds or image.sha(kernel) != digest:
        raise ValueError("unexpected reboot phase, medium or kernel")
    if phase == "seed":
        if os.fstat(fd).st_blocks:
            raise ValueError("the first boot requires a fresh unallocated medium")
    else:
        check_ext4(fd, recovery=phase in RESTARTS)
    cmd[cmd.index("-append") + 1] += f" nixith.mixed-boot={phase}"
    cmd += ["-drive", f"if=none,id=state,format=raw,file=/proc/self/fd/{fd},cache=writeback",
            "-device", "virtio-blk-pci,drive=state,serial=NIXITH-MIXED-74"]
    fds.append(fd)


def power_cut(cmd, work, fds, phase):
    """Stop only this QEMU child as soon as the guest acknowledges the checkpoint."""
    if phase not in CUTS:
        raise ValueError("unexpected interruption request")
    token = b"NIT-REBOOT cut=" + phase.removeprefix("cut-").encode("ascii")
    deadline = time.monotonic() + (180 if "tcg" in cmd else 90)
    serial = bytearray()
    partial = b""
    with sp.Popen(cmd, cwd=work, pass_fds=fds, stdin=sp.DEVNULL, stdout=sp.PIPE,
                  stderr=sp.STDOUT) as guest:
        try:
            while len(serial) < 1 << 20:
                wait = deadline - time.monotonic()
                if wait <= 0 or not select.select([guest.stdout], [], [], wait)[0]:
                    raise ValueError(f"{phase}: timed out before checkpoint")
                data = os.read(guest.stdout.fileno(), 8192)
                if not data:
                    raise ValueError(f"{phase}: guest exited before checkpoint: {bytes(serial[-640:])!r}")
                serial.extend(data)
                *lines, partial = (partial + data).split(b"\n")
                if any(line.removesuffix(b"\r") == token for line in lines):
                    guest.kill()
                    if guest.wait(timeout=10) != -signal.SIGKILL:
                        raise ValueError(f"{phase}: guest did not stop at checkpoint")
                    return bytes(serial)
            raise ValueError(f"{phase}: excessive serial output")
        finally:
            if guest.poll() is None:
                guest.kill()
                guest.wait()
