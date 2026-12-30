#!/usr/bin/env python3
"""Boot only the released ISO via QEMU -cdrom, with normal PC input and retained UEFI variables."""
from contextlib import contextmanager, ExitStack
import os
import secrets

from vm_console_install import Console, blank, command, entry, font, install, login, require, shutdown
from vm_diagnostic import qmp_process, vm


ALPHA = "e5a85e237c0090459068803d781f58f4f0adc6bc983d5ed6b2bb22d6589f789e"


def run(work, args):
    glyphs = font(work, args.font)
    password = secrets.token_hex(7)
    kvm = not args.tcg and os.uname().machine == "x86_64" and os.access("/dev/kvm", os.R_OK | os.W_OK)
    args.tcg = not kvm
    with ExitStack() as stack:
        # Keep the same NVRAM for installation and both subsequent power cycles.
        # Neither the project preview nor its SMBIOS, drive serial or USB controller is used.
        fw = {name: vm.copy_input(args.firmware / name, digest, stack) for name, digest in vm.FIRMWARE.items()}
        disk = blank(stack)

        @contextmanager
        def pc(cd=None):
            cmd = [os.environ.get("QEMU", "qemu-system-x86_64"), "-machine", "q35",
                   "-accel", "kvm" if kvm else "tcg", "-cpu", "host" if kvm else "max",
                   "-m", "1024", "-smp", "2", "-no-user-config", "-nodefaults",
                   "-display", "none", "-vga", "std", "-nic", "none", "-monitor", "none",
                   "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file=/proc/self/fd/{fw[vm.CODE]}",
                   "-drive", f"if=pflash,unit=1,format=raw,file=/proc/self/fd/{fw[vm.VARS]}",
                   "-drive", f"if=virtio,format=raw,file=/proc/self/fd/{disk}"]
            fds = [*fw.values(), disk]
            if cd is not None:
                cmd += ["-cdrom", f"/proc/self/fd/{cd}", "-boot", "order=d"]
                fds.append(cd)
            with qmp_process(work, cmd, fds) as (proc, monitor):
                yield Console(proc, monitor, glyphs, work)

        with ExitStack() as optical:
            with vm.regular(args.directory, vm.SIZES[vm.DISK]) as source:
                medium = vm.copy_stream(source, vm.DISK, ALPHA, optical)
            with pc(medium) as c:
                install(c, args, password)
        print("PASS standalone ISO, QEMU -cdrom, standard VGA, PS/2, default SMBIOS", flush=True)
        with pc() as c:
            login(c, args, password)
            require(command(c, "uname -r") == "7.4.0", "unexpected kernel")
            require(command(c, "cat /proc/1/comm") == "ninit", "wrong PID 1")
            require("worker" in command(c, "nixith ps"), "missing service")
            require(not command(c, "echo retained >note"), "cannot write to home")
            require("+ jq" in command(c, "nixith plan demo"), "missing pending change")
            require("Package generation 2" in command(c, "nixith apply demo"), "profile activation")
            require(command(c, "cat report.log") == "42", "report did not start")
            c.snapshot("external-first")
            c.line("off")
            shutdown(c)
        with pc() as c:
            login(c, args, password)
            require(command(c, "cat note") == "retained", "missing note after cold boot")
            require(command(c, "cat report.log") == "42\n42", "report did not run once per boot")
            require("Package generation 1" in command(c, "nixith rollback"), "profile rollback")
            require("generation 1 verified" in command(c, "nit verify"), "profile verification")
            c.snapshot("external-second")
            c.line("off")
            shutdown(c)
        print("PASS standalone instructions with retained OVMF variables and two boots without CD")


if __name__ == "__main__":
    entry(__doc__, run)
