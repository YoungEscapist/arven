"""Anonymous, fixed-size ext4 disks for two isolated reboot tests."""
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Medium:
    label: str
    volume: bytes
    serial: str
    argument: str
    event: bytes
    phases: tuple[str, ...]
    checkpoints: tuple[str, ...]

    @property
    def cuts(self):
        return tuple("cut-" + step for step in self.checkpoints)

    @property
    def restarts(self):
        return tuple("after-" + step for step in self.checkpoints)


SOURCE_PUBLICATION = ("source-staged", "source-renamed", "source-committed")
SOURCE = Medium("nixith-source-volatile", b"NIXITH-MIXED", "NIXITH-MIXED-74", "nixith.mixed-boot", b"NIT-REBOOT",
                ("seed", "resume", "recover", "damage", "rollback"), ("packages", "graph", "services", "commit") + SOURCE_PUBLICATION)
ACCESS = Medium("nixith-access-volatile", b"NIXITH-ACCESS", "NIXITH-ACCESS-74", "nixith.access-boot", b"NX-REBOOT",
                ("seed",), ("pending", "started", "stopped", "revoke", "revoke-rename", "revoked",
                            "restore", "restore-rename", "restored", "password", "password-rename", "changed"))
ENCRYPTED = Medium("nixith-access-luks-volatile", b"NIXITH-ACCESS", "NX-LUKS-ACCESS-74",
                   ACCESS.argument, ACCESS.event, ACCESS.phases, ACCESS.checkpoints)
PHASES, CHECKPOINTS = SOURCE.phases, SOURCE.checkpoints
CUTS, RESTARTS = SOURCE.cuts, SOURCE.restarts


def allocate(stack, medium=SOURCE):
    fd = os.memfd_create(medium.label, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    os.ftruncate(fd, SIZE)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, SEALS)
    return fd


def check(fd, medium=SOURCE):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink or info.st_size != SIZE or
            os.readlink(f"/proc/self/fd/{fd}") != f"/memfd:{medium.label} (deleted)" or
            fcntl.fcntl(fd, fcntl.F_GET_SEALS) != SEALS):
        raise ValueError("only the expected anonymous lab disk is supported")


def duplicate(stack, fd, medium=SOURCE):
    check(fd, medium)
    copy = allocate(stack, medium)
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


def check_ext4(fd, medium=SOURCE, *, recovery=False):
    check(fd, medium)
    # Primary ext4 superblock. Inspect it only with QEMU stopped.
    sb = os.pread(fd, 1024, 1024)
    if (len(sb) != 1024 or sb[0x38:0x3A] != b"\x53\xef" or
            sb[0x78:0x88].rstrip(b"\0") != medium.volume or
            bool(int.from_bytes(sb[0x60:0x64], "little") & 0x4) != recovery):
        raise ValueError(f"unexpected test ext4 volume or journal state (recovery={recovery})")


def check_luks(fd):
    # Only identify the lab's own container. The guest uses cryptsetup to
    # validate the metadata and checks the ext4 journal after opening it.
    check(fd, ENCRYPTED)
    header = os.pread(fd, 208, 0)
    if (header[:8] != b"LUKS\xba\xbe\x00\x02" or
            header[24:72].rstrip(b"\0") != b"NX-ACCESS-LAB" or
            header[168:208].rstrip(b"\0") != b"51da3770-5717-4527-930c-f65541573401"):
        raise ValueError("unexpected encrypted access lab medium")


def attach(cmd, fds, kernel, reboot, medium=SOURCE):
    fd, phase, digest = reboot
    check(fd, medium)
    if (phase not in medium.phases + medium.cuts + medium.restarts or fd in fds or
            image.sha(kernel) != digest):
        raise ValueError("unexpected reboot phase, medium or kernel")
    if phase == "seed":
        if os.fstat(fd).st_blocks:
            raise ValueError("the first boot requires a fresh unallocated medium")
    elif medium is ENCRYPTED:
        check_luks(fd)
    else:
        check_ext4(fd, medium, recovery=phase in medium.restarts)
    cmd[cmd.index("-append") + 1] += f" {medium.argument}={phase}"
    cmd += ["-drive", f"if=none,id=state,format=raw,file=/proc/self/fd/{fd},cache=writeback",
            "-device", f"virtio-blk-pci,drive=state,serial={medium.serial}"]
    fds.append(fd)


def power_cut(cmd, work, fds, phase, medium=SOURCE):
    """Stop only this QEMU child as soon as the guest acknowledges the checkpoint."""
    if phase not in medium.cuts:
        raise ValueError("unexpected interruption request")
    token = medium.event + b" cut=" + phase.removeprefix("cut-").encode("ascii")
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
                    # Never include a raw authentication transcript in diagnostics.
                    if medium in (ACCESS, ENCRYPTED):
                        failed = [line[:96] for line in serial.splitlines() if line.startswith(b"NX-REBOOT failed ")]
                        raise ValueError(f"{phase}: guest exited before checkpoint {failed[-1:]!r}")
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
