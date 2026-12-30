#!/usr/bin/env python3
"""Exercise a saved installer VM in a private copy of the preview tree."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import stat
import subprocess as sp
import sys
import tempfile

from console_guest import Console, ROOT, font
from diagnostic_screen import Monitor
# Import the portable test before vm_diagnostic adds the tools directory to sys.path.
from vm_console_portable import WRAPPER
from vm_console_install import SIZE, command, install, login, require, shutdown


INPUTS = (
    "preview",
    "tools/launcher.py",
    "tools/personal.py",
    "tools/console_runtime.py",
    "tools/uefi_runtime.py",
    "tools/console_saved.py",
)


def preview_cmd(env):
    options = ["--iso"] if env.get("EXPECT_ISO") else []
    return [sys.executable, "-B", "./preview", "installer", "--vm", "desk", *options]


# Audit each invocation before the portable wrapper hands the display to QMP.
AUDIT = r"""
import json
import os
import sys

args = sys.argv[1:]
if os.environ.get("DENY_QEMU"):
    with open(os.environ["DENY_QEMU"], "x") as denied:
        denied.write("QEMU was invoked\n")
    raise SystemExit("unexpected QEMU invocation")
drives = [args[i + 1].split(",") for i, flag in enumerate(args) if flag == "-drive"]
devices = [args[i + 1].split(",") for i, flag in enumerate(args) if flag == "-device"]
usb = any(device[0] == "usb-storage" and "drive=stick" in device for device in devices)
cd = any(device[0] == "ide-cd" and "drive=disc" in device for device in devices)
if usb and cd:
    raise SystemExit("multiple installation media")
target, = [drive for drive in drives if "id=target" in drive]
path, = [option[5:] for option in target if option.startswith("file=")]
if not path.startswith("/proc/self/fd/") or not path[14:].isdigit():
    raise SystemExit("expected an inherited RAM disk")
if not any(device[0] == "virtio-blk-pci" and "drive=target" in device for device in devices):
    raise SystemExit("expected the installed disk on virtio")
info = os.stat(path)
with open(os.environ["LAUNCHES"], "a") as log:
    print(json.dumps(["cd" if cd else "usb" if usb else None, os.getpid(), info.st_dev, info.st_ino, info.st_size,
                      args[args.index("-m") + 1]]), file=log)
"""


def copy_inputs(work, args):
    sources = {name: ROOT / name for name in INPUTS}
    if args.iso:
        import console_iso
        sources.update({f"tools/{src.name}": src for src in (ROOT / "tools").glob("*.py")})
        sources.update({f"build/console-iso-7.4/{name}": args.directory / name
                        for name in (console_iso.NAME, "BUILD.json", "README.ru.md", "SHA256SUMS")})
    else:
        sources.update({f"build/installer-7.4/{name}": args.directory / name
                        for name in ("disk.raw", "BOOTX64.EFI", "manifest.json")})
    sources.update({f"build/uefi-user/{name}": args.firmware / name
                    for name in ("OVMF_CODE.fd", "OVMF_VARS.fd")})
    for name, source in sources.items():
        require(stat.S_ISREG(source.lstat().st_mode), f"expected a regular build input at {source}")
        destination = work / name
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(source, destination)


@contextmanager
def preview(work, env, log):
    proc = sp.Popen(preview_cmd(env), cwd=work, env=env, stdin=sp.DEVNULL, stdout=log, stderr=log,
                    start_new_session=True)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=15)


def offline(work, env, marker, *options):
    result = sp.run([*preview_cmd(env), *options], cwd=work, env=dict(env, DENY_QEMU=str(marker)),
                    stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT, text=True, timeout=30)
    require(not marker.exists(), f"offline preview invoked QEMU\n{result.stdout}")
    return result


def snapshot_info(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size < SIZE, "missing compressed disk snapshot")
    return info.st_ino, info.st_size, info.st_ctime_ns


def exercise(work, tools, screens, args):
    copy_inputs(work, args)
    binary = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, "set QEMU to qemu-system-x86_64")
    glyphs = font(work, args.font)
    password = secrets.token_hex(7)
    wrapper = tools / "qemu"
    wrapper.write_text(f"#!{sys.executable} -I\n" + AUDIT + WRAPPER)
    wrapper.chmod(0o700)
    disk = work / "build/console-vms/desk/disk.nx"
    trace = work / "launches.jsonl"
    capture = str(work / "qmp")
    env = dict(PATH=str(work / "no-tools"), HOME=str(work), TMPDIR=str(work), LANG="C.UTF-8",
               QEMU=str(wrapper), EMULATOR=str(Path(binary).absolute()), CAPTURE=capture,
               LAUNCHES=str(trace))
    if args.iso:
        env["EXPECT_ISO"] = "1"

    with socket.socket(socket.AF_UNIX) as server, (screens / "preview.log").open("xb") as log:
        server.bind(capture)
        server.listen(2)
        server.settimeout(45)

        def console(proc, channel):
            return Console(proc, Monitor(channel, work), glyphs, screens)

        try:
            absent = offline(work, env, work / "absent-qemu", "--check")
            require(absent.returncode != 0 and "no installation saved for VM desk" in absent.stdout
                    and not (work / "build/console-vms").exists(), "read-only check created a VM directory")
            with preview(work, env, log) as proc:
                with server.accept()[0] as channel:
                    c = console(proc, channel)
                    locked = offline(work, env, work / "lock-qemu")
                    require(locked.returncode != 0 and "VM desk is already in use" in locked.stdout,
                            f"unexpected concurrent launch result\n{locked.stdout}")
                    install(c, args, password, wait=False)
                with server.accept()[0] as channel:
                    c = console(proc, channel)
                    login(c, args, password)
                    require(not command(c, "echo after-poweroff >note"), "failed to create home file")
                    require("Package generation 2  Service generation 2" in command(c, "nixith apply demo"),
                            "apply failed")
                    require(command(c, "cat report.log") == "42", "report did not start")
                    if args.iso:
                        checksum = command(c, "busybox sha256sum profile.nith | cut -d ' ' -f1")
                        require(len(checksum) == 64, "missing profile checksum")
                    c.snapshot("applied")
                    c.line("off")
                    shutdown(c)
            saved = snapshot_info(disk)
            checked = offline(work, env, work / "check-qemu", "--check")
            require(checked.returncode == 0, f"saved VM check failed\n{checked.stdout}")
            require(snapshot_info(disk) == saved, "--check changed the saved disk")
            if args.iso:
                draft = work / "копия.nith"
                export_env = dict(env, PATH=os.environ["PATH"])
                invalid = work / "build/console-iso-7.4/extra.nith"
                denied = offline(work, export_env, work / "deny-qemu", "--save-config", invalid)
                require(denied.returncode != 0 and not invalid.exists()
                        and "outside VM and distribution directories" in denied.stdout, "draft leaked into ISO kit")
                exported = offline(work, export_env, work / "export-qemu", "--save-config", draft)
                require(exported.returncode == 0, f"offline export failed\n{exported.stdout}")
                require(stat.S_IMODE(draft.lstat().st_mode) == 0o600
                        and hashlib.sha256(draft.read_bytes()).hexdigest() == checksum, "changed draft")
                require(snapshot_info(disk) == saved, "export changed saved VM")
                print("PASS offline profile export from a CD installation without the original disk.raw")

            with preview(work, env, log) as proc, server.accept()[0] as channel:
                c = console(proc, channel)
                login(c, args, password)
                require(command(c, "cat note") == "after-poweroff", "lost the home file")
                require(command(c, "cat report.log") == "42\n42", "report did not run once per boot")
                require("Package generation 1  Service generation 1" in command(c, "nixith rollback"),
                        "rollback failed")
                c.snapshot("rollback")
                c.line("off")
                shutdown(c)
            rolled_back = snapshot_info(disk)

            # QEMU exits successfully after QMP quit, even while the guest
            # has the filesystem mounted. Do not replace the last clean disk.
            with preview(work, env, log) as proc, server.accept()[0] as channel:
                c = console(proc, channel)
                login(c, args, password)
                require(not command(c, "echo interrupted >note && busybox sync"), "could not change home file")
                try:
                    c.monitor._execute("quit")
                except EOFError:
                    pass
                require(proc.wait(timeout=35) != 0, "dirty shutdown accepted")
            require("unclean guest shutdown" in (screens / "preview.log").read_text(),
                    "preview failed for the wrong reason")
            require(snapshot_info(disk) == rolled_back, "dirty shutdown replaced the last snapshot")

            with preview(work, env, log) as proc, server.accept()[0] as channel:
                c = console(proc, channel)
                login(c, args, password)
                require(command(c, "cat note") == "after-poweroff", "rollback affected the home file")
                require(command(c, "cat report.log") == "42\n42", "removed report started again")
                state = command(c, "nixith status")
                require("Package generation 1  Service generation 1" in state
                        and "jq " not in state and "report" not in state, "rollback did not persist")
                require("generation 1 verified" in command(c, "nit verify"), "rolled-back profile verification")
                c.snapshot("restored")
                c.line("off")
                shutdown(c)
            snapshot_info(disk)
            with disk.open("r+b") as stream:
                stream.seek(-1, os.SEEK_END)
                final = stream.read(1)[0]
                stream.seek(-1, os.SEEK_END)
                stream.write(bytes([final ^ 1]))
            corrupted = snapshot_info(disk)
            rejected = offline(work, env, work / "corrupt-qemu")
            require(rejected.returncode != 0 and "inconsistent VM snapshot checksum" in rejected.stdout,
                    "invalid snapshot accepted or mistaken for a new VM")
            require(snapshot_info(disk) == corrupted, "invalid snapshot was overwritten")
        except Exception as error:
            error.add_note((screens / "preview.log").read_text(errors="replace")[-2000:])
            raise

    launches = [json.loads(row) for row in trace.read_text().splitlines()]
    medium = "cd" if args.iso else "usb"
    require([row[0] for row in launches] == [medium, None, None, None, None], "unexpected QEMU launches or media")
    require(len({row[1] for row in launches}) == 5, "expected a separate QEMU for every boot")
    require(launches[0][2:4] == launches[1][2:4], "installation and first boot used different RAM disks")
    require(all(row[4:] == [SIZE, "1024"] for row in launches), "wrong RAM disk or VM memory size")
    print("PASS installation, exclusive access, saved disk check, restored home, persistent rollback, interrupted boot and corruption")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", nargs="?", type=Path)
    parser.add_argument("--iso", action="store_true", help="boot from a read-only CD in place of the USB drive")
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--screens", type=Path)
    # Use the longer installer wait limits so this also works with QEMU's TCG fallback.
    parser.set_defaults(bus="virtio", tcg=True)
    args = parser.parse_args()
    if args.directory is None:
        args.directory = ROOT / ("build/console-iso-7.4" if args.iso else "build/installer-7.4")
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with ExitStack() as stack:
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="nx-saved-", dir="/dev/shm")))
        tools = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="nx-qemu-")))
        if args.screens is None:
            screens = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        else:
            screens = args.screens.resolve()
            screens.mkdir(mode=0o700)
        exercise(work, tools, screens, args)


if __name__ == "__main__":
    main()
