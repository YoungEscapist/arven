#!/usr/bin/env python3
"""Boot an unmodified removable UEFI image and exercise its physical keyboard path."""
import argparse
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import signal
import socket
import subprocess as sp
import sys
import tempfile
import time

from diagnostic_screen import Monitor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_efi as efi
import uefi_runtime as vm


@contextmanager
def machine(work, firmware, *, medium=None, target=None, ps2=False, tcg=False, serial=None):
    """No host block devices. Fresh private firmware vars on each boot."""
    with ExitStack() as stack:
        fw = {name: vm.copy_input(firmware / name, digest, stack) for name, digest in vm.FIRMWARE.items()}
        cmd = vm.firmware(fw, "type=1,product=NixithTest", tcg=tcg)
        if not ps2:
            cmd[cmd.index("-machine")+1] += ",i8042=off"
        cmd += ["-device", "VGA", "-device", "qemu-xhci,id=usb"]
        if not ps2:
            cmd += ["-device", "usb-kbd,bus=usb.0,port=1"]
        fds = list(fw.values())
        if medium is not None:
            fds.append(medium)
            cmd += ["-drive", f"if=none,id=stick,format=raw,readonly=on,file=/proc/self/fd/{medium}",
                    "-device", "usb-storage,bus=usb.0,port=2,drive=stick,bootindex=1,removable=on"]
        if target is not None:
            target_args, target_fds = target
            cmd += target_args
            fds.extend(target_fds)
        if serial is not None:
            cmd += ["-serial", "stdio"]
        host, child = socket.socketpair()
        with host, child, (work / "qemu.log").open("ab") as log:
            cmd += ["-chardev", f"socket,id=monitor,fd={child.fileno()}",
                    "-object", "monitor-qmp,id=qm,chardev=monitor"]
            proc = sp.Popen(cmd, cwd=work, start_new_session=True, pass_fds=(*fds, child.fileno()),
                            stdin=sp.PIPE if serial else sp.DEVNULL,
                            stdout=sp.PIPE if serial else sp.DEVNULL, stderr=log)
            child.close()
            try:
                yield proc, Monitor(host, work)
            except BaseException:
                log.flush()
                sys.stderr.buffer.write((work / "qemu.log").read_bytes()[-1000:])
                raise
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(10)


def examine(work, directory, firmware, ps2, tcg):
    with ExitStack() as stack:
        fd = efi.load(directory, stack, "diagnostic")
        proc, monitor = stack.enter_context(machine(work, firmware, medium=fd, ps2=ps2, tcg=tcg))
        deadline = time.monotonic() + (90 if tcg else 35)
        while time.monotonic() < deadline:
            time.sleep(0.55)
            frame = monitor.screen()
            frame.save(work / "last.png")
            # Header contains a wide blue highlight. The full image is also
            # inspected independently when qualifying a new release.
            blue = frame.pixels.count(b"\x00\x00\xaa") + frame.pixels.count(b"\x00\x00\xa8")
            if blue > 2500:
                break
        else:
            raise TimeoutError("no diagnostic screen")
        frame.save(work / "overview.png")
        print("Overview", frame.width, frame.height, flush=True)
        for key, name in (("2", "pci"), ("3", "input"), ("4", "processes"), ("1", "return")):
            monitor.type_line(key)
            time.sleep(0.45)
            new = monitor.screen()
            new.save(work / (name + ".png"))
            changed = frame.diff(new)
            if changed < 1200:
                raise AssertionError(f"no response to {key}, only {changed} pixels changed")
            print(f"{name} {changed} changed pixels", flush=True)
            frame = new
        monitor.type_line("off")
        if proc.wait(timeout=20):
            raise AssertionError("poweroff failed")
        print("PASS UEFI", "PS/2" if ps2 else "USB without i8042", "offline keyboard, PCI and process pages, shutdown")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--ps2", action="store_true")
    parser.add_argument("--tcg", action="store_true")
    opts = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with ExitStack() as stack:
        dest = opts.screens
        if dest is None:
            dest = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        else:
            dest.mkdir(mode=0o700)
        examine(dest.resolve(), opts.directory, opts.firmware, opts.ps2, opts.tcg)
