#!/usr/bin/env python3
"""Exercise the actual console installer using only anonymous QEMU media."""
import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import json
import re
import os
from pathlib import Path
import secrets
import tempfile
import time

from console_guest import Console, font
from console_installed import verify
import installer_guest
from vm_diagnostic import ROOT, machine, efi


SIZE = 512 << 20
DRIVES = {"virtio": "vda", "sata": "sda", "nvme": "nvme0n1"}
MODELS = {"virtio": "virtio-blk-pci", "sata": "ide-hd,bus=ide.0", "nvme": "nvme"}
BOUNDS = fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def blank(stack, size=SIZE):
    fd = os.memfd_create("nx-install-test", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    os.ftruncate(fd, size)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, BOUNDS)
    return fd


def target(fd, bus):
    require(os.readlink(f"/proc/self/fd/{fd}").startswith("/memfd:nx-install-test")
            and fcntl.fcntl(fd, fcntl.F_GET_SEALS) == BOUNDS, "anonymous guest disk required")
    model = MODELS[bus]
    return (["-drive", f"if=none,id=target,format=raw,file=/proc/self/fd/{fd},cache=writeback",
             "-device", f"{model},drive=target,bootindex=2,serial=NX-test-1"], [fd])


@contextmanager
def guest(work, args, glyphs, fd, medium=None):
    with machine(work, args.firmware, medium=medium, target=target(fd, args.bus),
                 tcg=args.tcg, ps2=args.ps2) as (proc, monitor):
        yield Console(proc, monitor, glyphs, work)


def shutdown(c):
    require(c.proc.wait(timeout=35) == 0, "guest did not power off")


def install(c, args, password, *, wait=True, name=None, tui=None):
    if name is None:
        name = DRIVES[args.bus]
    if tui is None:
        tui = installer_guest.default_disk(c, args)
    if tui:
        installer_guest.install(c, args, password, name=name)
        if wait:
            shutdown(c)
        return
    c.snapshot("select")
    require(name in c.text(), "test drive absent")
    print(f"Detected {name}", flush=True)
    c.line(name)
    c.wait("New password:")
    c.line(password)
    c.wait("Confirm password:")
    c.line(password)
    screen = c.wait(f"Type 'install {name}'")
    require(password not in screen, "unexpected tty echo")
    c.snapshot("confirm")
    c.line(f"install {name}")
    screen = c.wait("Installation complete.", timeout=90)
    require("Warning:" not in screen and "Stopped:" not in screen, "installer diagnostics")
    c.snapshot("installed")
    if wait:
        shutdown(c)
        print("PASS installation, EFI written and verified, poweroff", flush=True)


def login(c, args, password):
    c.wait("Password:", timeout=120 if args.tcg else 40)
    c.line(password)
    screen = c.wait("nixith>")
    require("Welcome, demo." in screen and password not in screen, "local login")
    print("PASS authenticated boot without USB or prior firmware variables", flush=True)


def command(c, cmd):
    prompt = "nixith> "
    c.line(cmd)
    start = prompt + cmd + "\n"
    screen = c.wait(start)
    deadline = time.monotonic() + 30
    while not screen.endswith(prompt.rstrip()):
        if time.monotonic() >= deadline:
            c.snapshot("stalled")
            raise TimeoutError(f"no prompt after {cmd!r}")
        time.sleep(0.1)
        screen = c.text()
    require(start in screen, f"missing input echo for {cmd!r}")
    return screen.rsplit(start, 1)[1].removesuffix(prompt.rstrip()).rstrip()


def first(c):
    require(command(c, "id") == "uid=1000(demo) gid=1000(demo)", "wrong login identity")
    require(command(c, "uname -r") == "7.4.0", "wrong kernel")
    require(command(c, "cat /proc/1/comm") == "ninit", "wrong system manager")
    require(re.search(r"worker\s+up\s+[0-9]+\s+process", command(c, "nixith ps")), "worker missing")
    require("generation 1 verified" in command(c, "nit verify"), "could not verify first profile")
    require(not command(c, "echo retained >note"), "failed to create home file")
    require("Package generation 2  Service generation 2" in command(c, "nixith apply demo"), "apply failed")
    require(command(c, "cat report.log") == "42", "report did not start")
    require("jq " in command(c, "nixith status"), "jq not active")
    c.snapshot("profile")


def second(c):
    require(command(c, "cat note") == "retained", "lost home file")
    require(re.search(r"report\s+up\s+-\s+scripted", command(c, "nixith ps")), "lost service")
    names = [row.split()[0] for row in command(c, "nit list").splitlines()]
    require(names == ["hello", "jq", "ripgrep"], "wrong persisted package selection")
    require(command(c, "cat report.log") == "42\n42", "report did not run once per boot")
    require("Package generation 1  Service generation 1" in command(c, "nixith rollback"), "rollback failed")
    state = command(c, "nixith status")
    require("Package generation 1  Service generation 1" in state and "jq " not in state and "report" not in state,
            "rollback left stale packages or services")
    c.snapshot("rollback")


def third(c):
    require(command(c, "cat note") == "retained", "rollback affected the home file")
    require(command(c, "cat report.log") == "42\n42", "removed report started again")
    state = command(c, "nixith status")
    require("Package generation 1  Service generation 1" in state and "jq " not in state and "report" not in state,
            "rollback did not persist")
    require("generation 1 verified" in command(c, "nit verify"), "rolled-back profile verification")
    require("/ninit." in command(c, "cat /proc/self/cgroup"), "console cgroup missing")
    # Leave a detached descendant with cwd in /home/demo. A clean unmount
    # requires ninit to drain the whole service group, even after logout.
    command(c, "busybox setsid /bin/busybox sleep 180 </dev/null >/dev/null 2>&1 &")
    require(re.search(r"\d+\s+demo\s+\S+\s+/bin/busybox sleep 180", command(c, "ps | grep '[s]leep 180'")),
            "background process did not start")
    c.snapshot("restored")


def run(work, args):
    glyphs = font(work, args.font)
    password = secrets.token_hex(7)
    with ExitStack() as stack:
        medium = efi.load(args.directory, stack, "install")
        fd = blank(stack)
        with guest(work, args, glyphs, fd, medium) as c:
            install(c, args, password)
        expected = json.loads((args.directory / "manifest.json").read_bytes())["details"]["system_template"][efi.APP]
        disk = verify(fd, expected)
        print("PASS independent GPT, personalized EFI and ext4 checks", flush=True)
        for step in (first, second, third):
            with guest(work, args, glyphs, fd) as c:
                login(c, args, password)
                if step is first:
                    c.snapshot("login")
                try:
                    step(c)
                except BaseException:
                    if c.proc.poll() is None:
                        c.snapshot("error")
                    raise
                c.line("off")
                shutdown(c)
            require(verify(fd, expected) == disk, "disk changed between boots")
            print(f"PASS {step.__name__} boot, clean ext4 unmount", flush=True)
        print(f"PASS Linux 7.4.0 on {args.bus}, home, packages, services, persistent rollback")


def entry(description, run, *, multi_bus=False, allow_tcg=True, storage_buses=()):
    parser = argparse.ArgumentParser(description=description, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--screens", type=Path)
    parser.set_defaults(bus="virtio", tcg=False, ps2=False)
    if multi_bus or storage_buses:
        parser.add_argument("--bus", choices=storage_buses or DRIVES, required=bool(storage_buses))
    if multi_bus:
        parser.add_argument("--ps2", action="store_true")
    if allow_tcg:
        parser.add_argument("--tcg", action="store_true")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with ExitStack() as stack:
        if args.screens is None:
            work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        else:
            work = args.screens
            work.mkdir(mode=0o700)
        run(work.resolve(), args)


if __name__ == "__main__":
    entry(__doc__, run, multi_bus=True)
