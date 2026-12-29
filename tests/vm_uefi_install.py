#!/usr/bin/env python3
"""Install from an ephemeral UEFI USB onto a new anonymous disk, then boot that exact disk."""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

from uefi_installed import verify
from vm_uefi import environment, require, snapshot, vm
import uefi_install


SIZE = vm.SIZES[vm.DISK]
BOUNDS = fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW
FINAL = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SEAL
REFUSALS = ("smbios", "firmware", "serial", "size", "not-empty", "extra", "readonly")


def blank(stack, *, short=False, dirty=False):
    """There is no argument for a destination path or existing file descriptor."""
    fd = os.memfd_create("nixith-new-target", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    size = SIZE - (512 if short else 0)
    os.ftruncate(fd, size)
    if dirty:
        require(os.pwrite(fd, b"\x01", size - 1) == 1, "failed to prepare non-empty disk")
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, BOUNDS)
    return fd


def sha(fd):
    with open(f"/proc/self/fd/{fd}", "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def command(files, medium, disk, serial, *, tcg, refusal, extra):
    """Compose the isolated QEMU boot from RAM objects only."""
    require(re.fullmatch(r"NX-[a-f0-9]{16}", serial), "invalid installation serial")
    require(refusal is None or refusal in REFUSALS, "unexpected refusal case")
    require((extra is not None) == (refusal == "extra"), "unexpected second disk")
    descriptors = [files[vm.CODE], files[vm.VARS], medium, disk] + ([] if extra is None else [extra])
    require(len(set(descriptors)) == len(descriptors), "aliased test backing stores")
    for fd in descriptors:
        require(os.readlink(f"/proc/self/fd/{fd}").startswith("/memfd:"), "expected anonymous device")
        seals = fcntl.fcntl(fd, fcntl.F_GET_SEALS)
        require(seals & BOUNDS == BOUNDS, "resizable test device")
        if fd in (medium, files[vm.CODE]):
            require(seals & FINAL == FINAL, "unsealed installer or firmware")
        if fd in (disk, extra):
            require(os.readlink(f"/proc/self/fd/{fd}").startswith("/memfd:nixith-new-target "),
                    "expected disposable target")
    product = "WrongVM" if refusal == "firmware" else "DisposableVM"
    dmi = "INVALID" if refusal == "smbios" else serial
    virtio = "INVALID" if refusal == "serial" else serial
    readonly = "readonly=on," if refusal == "readonly" else ""
    identity = f"type=1,manufacturer=NixithTest,product={product},serial={dmi}"
    args = vm.firmware(files, identity, tcg=tcg) + [
        "-device", "qemu-xhci,id=usb",
        "-drive", f"if=none,id=install,format=raw,readonly=on,file=/proc/self/fd/{medium}",
        "-device", "usb-storage,bus=usb.0,drive=install,removable=on,bootindex=1",
        "-drive", f"if=none,id=target,format=raw,{readonly}file=/proc/self/fd/{disk}",
        "-device", f"virtio-blk-pci,drive=target,serial={virtio}",
        "-serial", "stdio", "-boot", "strict=on"]
    if extra is not None:
        args += ["-drive", f"if=none,id=other,format=raw,file=/proc/self/fd/{extra}",
                 "-device", "virtio-blk-pci,drive=other,serial=ADDITIONAL"]
    require(args.count("-nic") == 1 and args[args.index("-nic") + 1] == "none", args)
    require("-nodefaults" in args and "-no-user-config" in args and not set(args).intersection({
        "-kernel", "-initrd", "-append", "-bios", "-netdev", "-net", "-blockdev",
        "-fsdev", "-virtfs", "-hda", "-hdb", "-cdrom"}), args)
    return args, tuple(descriptors)


def exercise(directory, work, medium, *, tcg=False, refusal=None):
    env = environment(directory, work, user=True)
    del env["NIXITH_USER_UEFI"]
    hashes = vm.manifest(directory, user=True)
    require(medium.payload == hashes[vm.DISK] and sha(medium.fd) == medium.sha256, "installer image changed")
    with ExitStack() as target:
        disk = blank(target, short=refusal == "size", dirty=refusal == "not-empty")
        extra = blank(target) if refusal == "extra" else None
        disks = [disk] if extra is None else [disk, extra]
        before = [sha(fd) for fd in disks]
        with ExitStack() as firmware:
            files = {name: vm.copy_input(directory / name, hashes[name], firmware) for name in (vm.CODE, vm.VARS)}
            args, passed = command(files, medium.fd, disk, medium.serial, tcg=tcg, refusal=refusal, extra=extra)
            args[0] = env.pop("QEMU")
            try:
                result = sp.run(args, cwd=work, env=env, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT,
                                pass_fds=passed, timeout=300, start_new_session=True)
            except sp.TimeoutExpired as error:
                sys.stderr.buffer.write((error.stdout or b"")[-1800:])
                raise
        for fd in disks:
            fcntl.fcntl(fd, fcntl.F_ADD_SEALS, FINAL)
        after = [sha(fd) for fd in disks]
        log = result.stdout.decode(errors="replace").replace("\r", "")
        accel = args[args.index("-accel") + 1].upper()
        require(result.returncode == 0 and "Kernel panic" not in log and "Unknown command" not in log, log[-1800:])
        require(not any(work.iterdir()) and sha(medium.fd) == medium.sha256, "host inputs changed")
        if refusal:
            require(before == after, "a refused installation modified the target")
            require("NIXITH-INSTALL-WRITE" not in log and "NIXITH-INSTALL-OK" not in log, log[-1800:])
            if refusal == "smbios":
                require(log.count("NIXITH-REFUSED-VM-ONLY") == 1 and "NIXITH-UEFI" not in log
                        and "NIXITH-INSTALL-" not in log and "EFI stub:" not in log, log[-1800:])
            else:
                stage = "target" if refusal in ("extra", "readonly") else refusal
                require("NIXITH-UEFI Linux 7.4.0 installer" in log and
                        log.count(f"NIXITH-INSTALL-REFUSED {stage}\n") == 1, log[-1800:])
            print("PASS", accel, refusal, "refused before writing, all target bytes unchanged", flush=True)
            return
        for marker in ("NIXITH-UEFI Linux 7.4.0 installer", "NIXITH-INSTALL-VM", "NIXITH-INSTALL-WRITE",
                       f"NIXITH-INSTALL-OK {medium.payload}\n"):
            require(log.count(marker) == 1, log[-1800:])
        require("NIXITH-INSTALL-REFUSED" not in log and after == [medium.payload] and before != after, log[-1800:])
        print("PASS", accel, "UEFI USB installation, guest read-back and host SHA-256", after[0], flush=True)
        verify(directory, work, disk, tcg=tcg)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path, help="trusted read-only build/uefi-user input")
    parser.add_argument("--tcg", action="store_true", help="force CPU emulation")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    directory = options.directory.absolute()
    vm.manifest(directory, user=True)
    before = snapshot(directory)
    with ExitStack() as stack:
        medium = uefi_install.prepare(directory, stack)
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="UEFI install "))).resolve()
        for case in (*REFUSALS, None):
            exercise(directory, work, medium, tcg=options.tcg, refusal=case)
    require(before == snapshot(directory), "changed the original UEFI inputs")


if __name__ == "__main__":
    main()
