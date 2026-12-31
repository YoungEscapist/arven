#!/usr/bin/env python3
"""Boot only the reviewed workstation ISO with stock QEMU, no preview and no volume channel."""
from contextlib import contextmanager, ExitStack
import os
import secrets

from vm_console_install import Console, blank, command, entry, font, require, shutdown
from vm_diagnostic import ROOT, qmp_process, vm
from vm_workstation import install
from vm_workstation_desktop import chord, terminal, wait_frame


def run(work, args):
    checksums = (ROOT / "docs/results/workstation-7.4/release.sha256").read_text().splitlines()
    digest, filename = checksums[0].split()
    require(filename == "NixithOS-Next-Workstation-7.4-x86_64.iso", "unexpected reference ISO")
    glyphs = font(work, args.font)
    password, phrase = secrets.token_hex(7), secrets.token_hex(10)
    kvm = not args.tcg and os.uname().machine == "x86_64" and os.access("/dev/kvm", os.R_OK | os.W_OK)
    args.tcg = not kvm
    with ExitStack() as stack:
        # Keep the new machine's UEFI variable store between power cycles.
        fw = {name: vm.copy_input(args.firmware / name, sha, stack) for name, sha in vm.FIRMWARE.items()}
        disk = blank(stack)

        @contextmanager
        def pc(cd=None, *, wired=False):
            cmd = [os.environ.get("QEMU", "qemu-system-x86_64"), "-machine", "q35",
                   "-accel", "kvm" if kvm else "tcg", "-cpu", "host" if kvm else "max",
                   "-m", "2048", "-smp", "2", "-no-user-config", "-nodefaults",
                   "-display", "none", "-vga", "std", "-monitor", "none",
                   "-device", "qemu-xhci", "-device", "usb-kbd", "-device", "usb-tablet",
                   "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file=/proc/self/fd/{fw[vm.CODE]}",
                   "-drive", f"if=pflash,unit=1,format=raw,file=/proc/self/fd/{fw[vm.VARS]}",
                   "-drive", f"if=virtio,format=raw,file=/proc/self/fd/{disk}"]
            cmd += ["-nic", "user,model=virtio-net-pci,restrict=on,ipv6=off" if wired else "none"]
            fds = [*fw.values(), disk]
            if cd is not None:
                cmd += ["-cdrom", f"/proc/self/fd/{cd}", "-boot", "order=d"]
                fds.append(cd)
            with qmp_process(work, cmd, fds) as (proc, monitor):
                c = Console(proc, monitor, glyphs, work)
                if cd is None:
                    c.wait("Disk passphrase (Enter to power off)", timeout=160 if args.tcg else 55)
                    c.line(phrase)
                    c.wait("Password:", timeout=160 if args.tcg else 50)
                    c.line(password)
                    require("Welcome, demo." in c.wait("nixith>"), "login failed")
                yield c
                if cd is None:
                    c.line("off")
                    c.wait("LUKS2 data closed.", timeout=40)
                    shutdown(c)

        with ExitStack() as optical:
            with vm.regular(args.directory, vm.SIZES[vm.DISK]) as source:
                medium = vm.copy_stream(source, vm.DISK, digest, optical)
            with pc(medium) as c:
                install(c, args, password, phrase)
        print("PASS offline QEMU -cdrom with no preview SMBIOS or VirtIO control channel", flush=True)
        with pc(wired=True) as c:
            require(command(c, "uname -r") == "7.4.0", "kernel mismatch")
            require(command(c, "cat /proc/1/comm") == "ninit", "wrong PID 1")
            require("10.0.2.15/24" in command(c, "net wait"), "missing restricted DHCP")
            c.line("desktop")
            wait_frame(c, "external-desktop", lambda f: f.width >= 800 and f.height >= 600 and
                       f.pixels[:f.width*56*3].count(bytes.fromhex("1a2832")) > 2200,
                       timeout=65 if args.tcg else 18)
            chord(c, "meta_l", "ret")
            wait_frame(c, "external-foot", terminal, timeout=40 if args.tcg else 12)
            c.line("echo visible >external-note")
            # Switch focus away from the writing terminal before leaving IWC.
            chord(c, "meta_l", "ret")
            c.monitor.key("f12")
            c.wait("Returned to the console.", timeout=35)
            require(command(c, "cat external-note") == "visible", "graphical terminal input failed")
            c.snapshot("external-tty")
        print("PASS stock VGA, USB keyboard, IWC, Foot, restricted network and volume close", flush=True)
        with pc() as c:
            require("Offline" in command(c, "net status"), "unexpected network")
            require(command(c, "cat external-note") == "visible", "lost state")
            require("generation 1 verified" in command(c, "nit verify"), "package check failed")
            c.snapshot("external-offline")
        print("PASS independent re-unlock with retained UEFI variables, no CD and no network", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
