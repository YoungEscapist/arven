"""Boot only the sealed installation result under a fresh instance of OVMF."""
from contextlib import ExitStack
import fcntl
import hashlib
import os
import signal
import stat
import subprocess as sp
import sys

from vm_uefi import Serial, check_machine, environment, personal, require, vm


def check_disk(fd, hashes):
    """Leave the caller's descriptor, file offset and ownership unchanged."""
    info = os.fstat(fd)
    require(stat.S_ISREG(info.st_mode) and info.st_size == vm.SIZES[vm.DISK]
            and os.readlink(f"/proc/self/fd/{fd}").startswith("/memfd:"), "expected an installed RAM disk")
    seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL
    require(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & seals == seals, "installed disk must be sealed before boot")
    digest = hashlib.sha256()
    offset = 0
    while offset < info.st_size:
        data = os.pread(fd, min(1 << 20, info.st_size - offset), offset)
        require(data, "short read of the installed disk")
        digest.update(data)
        offset += len(data)
    require(digest.hexdigest() == hashes[vm.DISK], "installed disk differs from the verified user image")
    vm.check_layout(fd, hashes)


def verify(directory, work, disk_fd, *, tcg=False):
    """Use only the installer target and two fresh firmware descriptors, without the installer."""
    require(os.getuid() and os.geteuid(), "run as a normal user")
    hashes = vm.manifest(directory, user=True)
    check_disk(disk_fd, hashes)
    env = environment(directory, work, user=True)
    del env["NIXITH_USER_UEFI"]
    before = set(work.iterdir())
    with ExitStack() as stack:
        inputs = {name: vm.copy_input(directory / name, hashes[name], stack) for name in (vm.CODE, vm.VARS)}
        inputs[vm.DISK] = disk_fd
        args = vm.command(inputs, tcg=tcg, user=True)
        args[0] = env.pop("QEMU")
        drives = [args[i + 1] for i, flag in enumerate(args) if flag == "-drive"]
        require(drives == [
            f"if=pflash,unit=0,format=raw,readonly=on,file=/proc/self/fd/{inputs[vm.CODE]}",
            f"if=pflash,unit=1,format=raw,file=/proc/self/fd/{inputs[vm.VARS]}",
            f"if=none,id=lab,format=raw,readonly=on,file=/proc/self/fd/{disk_fd}",
        ], drives)
        with sp.Popen(args, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT,
                      pass_fds=tuple(inputs.values()), start_new_session=True) as proc:
            serial = Serial(proc)

            def check(cmd, *, timeout=180):
                return serial.command(cmd, timeout=timeout)

            try:
                log = serial.wait(b"nixith> ", timeout=300)
                for marker in (b"NIXITH-UEFI Linux 7.4.0 user", b"NIXITH-INIT ninit ", b"NIXITH-TTY ninit ", b"UID 1000"):
                    require(marker in log, (marker, log[-1600:]))
                require(b"NIXITH-INSTALL-" not in log, "installer ran on second boot")
                accel = check_machine(proc.pid, directory, tcg, user=True)
                serial.wait_boot(timeout=90)
                check('test "$(uname -mr)" = "7.4.0 x86_64" && test "$(cat /proc/1/comm)" = ninit')
                check('test "$(cat /sys/firmware/efi/fw_platform_size)" = 64')
                check("busybox grep -Eq '(^| )nixith[.]efi=1( |$)' /proc/cmdline")
                check("! busybox grep -q 'nixith[.]install=' /proc/cmdline")
                check('test "$(ls /sys/class/net)" = lo && test ! -e /dev/vport0p1')
                personal(check)
                serial.wait_boot(timeout=90)
                serial.send("off")
                output, _ = proc.communicate(timeout=90)
                require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output
                        and b"Kernel panic" not in serial.data + output, output[-1000:])
            except BaseException:
                sys.stderr.buffer.write(serial.data[-2600:])
                raise
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=10)
    check_disk(disk_fd, hashes)
    require(set(work.iterdir()) == before, "unexpected host files after boot")
    print("PASS", accel, "installed GPT without installer, fresh OVMF, Linux 7.4.0 ninit,",
          "demo UID 1000, report 42, rollback and unchanged sealed disk")
