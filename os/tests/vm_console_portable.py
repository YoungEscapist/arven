#!/usr/bin/env python3
"""Boot a standalone installer away from the build tree and run a persistent package edit."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess as sp
import sys
import tempfile
import zipfile

from console_guest import Console, font
from console_portable import trusted
from diagnostic_screen import Monitor
from vm_console_account import restart
from vm_console_install import command, install, login, require, shutdown


# Replace only the UI surface. Inspect QEMU's actual inherited descriptors
# in both invocations. There is no disk pathname option in the zipapp.
WRAPPER = r"""
import os
import socket
import sys

args = sys.argv[1:]
def check(ok):
    if not ok:
        raise SystemExit("unexpected preview machine")
check(args[args.index("-display")+1] == "gtk,gl=off")
check(args[args.index("-nic")+1] == "none")
check("-no-user-config" in args and "-nodefaults" in args)
drives = [args[i+1] for i, flag in enumerate(args) if flag == "-drive"]
expected = ["OVMF_CODE.fd", "OVMF_VARS.fd", "nx-console-preview"]
if "-no-reboot" in args:
    if os.environ.get("EXPECT_ISO"):
        expected.append("disk.raw")
        check(any({"id=disc", "media=cdrom", "readonly=on"} <= set(drive.split(",")) for drive in drives))
    else:
        expected.insert(2, "disk.raw")
        check(any("id=stick" in drive and "readonly=on" in drive for drive in drives))
check(len(drives) == len(expected))
for name, drive in zip(expected, drives):
    target = next(item[5:] for item in drive.split(",") if item.startswith("file="))
    check(target.startswith("/proc/self/fd/") and target[14:].isdigit())
    check(os.readlink(target) == "/memfd:" + name + " (deleted)")
args[args.index("-display")+1] = "none"
conn = socket.socket(socket.AF_UNIX)
conn.connect(os.environ["CAPTURE"])
conn.set_inheritable(True)
args += ["-chardev", "socket,id=monitor,fd=" + str(conn.fileno()), "-object", "monitor-qmp,id=qm,chardev=monitor"]
qemu = os.environ["EMULATOR"]
os.execv(qemu, [qemu, *args])
"""


def exercise(work, args, screens):
    binary = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, "set QEMU to qemu-system-x86_64")
    glyphs = font(work, args.font)
    password = secrets.token_hex(7)
    bundle = work / "Установка NixithOS.pyz"
    shutil.copyfile(args.bundle, bundle)
    with zipfile.ZipFile(bundle) as archive:
        trusted(archive)
    before = bundle.stat()
    # The temporary tools directory may live on a different filesystem from
    # the archive, including a noexec tmpfs containing all of the large files.
    with tempfile.TemporaryDirectory(prefix="nx-qemu-") as tools, \
            socket.socket(socket.AF_UNIX) as server, (screens / "preview.log").open("xb") as log:
        wrapper = Path(tools) / "qemu"
        wrapper.write_text(f"#!{sys.executable} -I\n" + WRAPPER)
        wrapper.chmod(0o700)
        sock = str(work / "qmp")
        server.bind(sock)
        server.listen(2)
        server.settimeout(45)
        env = dict(PATH=str(work / "no-tools"), HOME=str(work), TMPDIR=str(work), QEMU=str(wrapper),
                   EMULATOR=str(Path(binary).absolute()), CAPTURE=sock, LANG="C.UTF-8")
        proc = sp.Popen([sys.executable, "-I", str(bundle)], cwd=work, env=env, stdin=sp.DEVNULL,
                        stdout=log, stderr=log, start_new_session=True)
        try:
            with server.accept()[0] as channel:
                c = Console(proc, Monitor(channel, work), glyphs, screens)
                install(c, args, password, wait=False)
            with server.accept()[0] as channel:
                c = Console(proc, Monitor(channel, work), glyphs, screens)
                login(c, args, password)
                require(command(c, "nixith source") == "/home/demo/profile.nith", "wrong profile path")
                require("Draft updated" in command(c, "nixith add jq tree micro"), "draft edit")
                plan = command(c, "nixith plan")
                require(all("+ " + name in plan for name in ("jq", "micro", "tree")), "incomplete plan")
                require("Package generation 2" in command(c, "nixith apply"), "apply")
                require("jq-1." in command(c, "jq --version"), "jq not executable")
                require("Version:" in command(c, "micro -version"), "micro not executable")
                require("tree v" in command(c, "tree --version"), "tree not executable")
                c.snapshot("tools")
                restart(c)
                login(c, args, password)
                require("generation 2 verified" in command(c, "nit verify"), "profile did not persist")
                require("jq-1." in command(c, "jq --version"), "PATH did not persist")
                require("Package generation 1" in command(c, "nixith rollback"), "rollback")
                require(command(c, "command -v jq || echo removed") == "removed", "jq still selected")
                c.snapshot("restart")
                c.line("off")
                shutdown(c)
        except BaseException:
            log.flush()
            sys.stderr.buffer.write((screens / "preview.log").read_bytes()[-1200:])
            if "c" in locals() and proc.poll() is None:
                try:
                    c.snapshot("error")
                except (OSError, EOFError, RuntimeError):
                    pass
            raise
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=15)
        Path(sock).unlink()
    require(list(work.iterdir()) == [bundle] and bundle.stat().st_ctime_ns == before.st_ctime_ns,
            "the preview changed the archive or left host files behind")
    print("PASS zipapp in an empty home, two QEMU launches, applied local tools, reboot and rollback")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--font", type=Path)
    parser.add_argument("--screens", type=Path)
    parser.set_defaults(bus="virtio", tcg=False)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with ExitStack() as stack:
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="nx-zip-", dir="/dev/shm")))
        if args.screens is None:
            screens = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        else:
            screens = args.screens.resolve()
            screens.mkdir(mode=0o700)
        exercise(work, args, screens)


if __name__ == "__main__":
    main()
