#!/usr/bin/env python3
"""Install from an unpacked tester kit, then reopen its encrypted VM after moving the kit."""
from contextlib import contextmanager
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
import time

from diagnostic_screen import Monitor
from vm_console_install import Console, command, entry, font, require
from vm_workstation import install
from vm_workstation_desktop import click, panel, terminal, wait_frame
import workstation_release


# Observe one private QEMU process. Only change the display backend and
# restrict the optional user network to the built-in virtual DHCP server.
WRAPPER = r"""
import os
import socket
import sys

def require(ok):
    if not ok:
        sys.exit("unexpected workstation machine")

args = sys.argv[1:]
setup = "-no-reboot" in args
require("-nodefaults" in args and "-no-user-config" in args)
require(args[args.index("-display")+1] == "gtk,gl=off,zoom-to-fit=on")
require(not any(x in args for x in ("-virtfs", "-fsdev", "-blockdev", "-hda", "-cdrom", "-net")))
expected = ["OVMF_CODE.fd", "OVMF_VARS.fd", "nx-console-preview"]
if setup:
    expected.append("disk.raw")
drives = [args[i+1] for i, key in enumerate(args) if key == "-drive"]
require(len(drives) == len(expected))
for name, drive in zip(expected, drives):
    path = next(x[5:] for x in drive.split(",") if x.startswith("file="))
    require(path.startswith("/proc/self/fd/") and path[14:].isdigit())
    require(os.readlink(path) == "/memfd:" + name + " (deleted)")
if setup:
    require("media=cdrom,readonly=on" in drives[-1])
if setup or os.environ["MODE"] == "offline":
    require("-netdev" not in args and args[args.index("-nic")+1] == "none")
else:
    idx = args.index("-netdev")+1
    require(args[idx] == "user,id=eth,ipv4=on,ipv6=off" and args.count("-netdev") == 1)
    args[idx] += ",restrict=on"
    require("type=1,product=NixithDesktop" in args)
args[args.index("-display")+1] = "none"
conn = socket.socket(socket.AF_UNIX)
conn.connect(os.environ["CAPTURE"])
conn.set_inheritable(True)
args.extend(["-chardev", "socket,id=monitor,fd=" + str(conn.fileno()),
             "-object", "monitor-qmp,id=qm,chardev=monitor"])
binary = os.environ["EMULATOR"]
os.execv(binary, [binary, *args])
"""


def exercise(root, screens, args):
    kit = root / "Переносимая ВМ"
    shutil.copytree(args.directory, kit, copy_function=shutil.copyfile)
    glyphs = font(root, args.font)
    password, phrase = secrets.token_hex(7), secrets.token_hex(10)
    home, state = root / "home", root / "state"
    home.mkdir(mode=0o700)
    snap = state / "nixith-next/workstation/console-vms/studio/disk.nx"
    binary = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, "QEMU not found")
    with tempfile.TemporaryDirectory(prefix="nx-qemu-") as tools, socket.socket(socket.AF_UNIX) as server:
        wrapper = Path(tools) / "qemu"
        wrapper.write_text(f"#!{sys.executable} -I\n" + WRAPPER)
        wrapper.chmod(0o700)
        sock = str(root / "qmp")
        server.bind(sock)
        server.listen(2)
        server.settimeout(120 if args.tcg else 45)
        env = dict(PATH=str(home), HOME=str(home), XDG_STATE_HOME=str(state), TMPDIR=str(root),
                   QEMU=str(wrapper), EMULATOR=str(Path(binary).absolute()), CAPTURE=sock, LANG="C.UTF-8")

        def cli(*flags):
            return [sys.executable, "-I", str(kit / "run.pyz"), "--vm", "studio", *flags]

        def check(expect_ok):
            done = sp.run(cli("--check"), env=env, cwd=home, stdout=sp.PIPE, stderr=sp.STDOUT, timeout=30)
            require((done.returncode == 0) == expect_ok and b"Traceback" not in done.stdout, str(done.stdout))

        @contextmanager
        def launch(mode, *flags):
            if args.tcg:
                flags += ("--tcg",)
            with (screens / (mode + ".log")).open("xb") as log:
                proc = sp.Popen(cli(*flags), env=dict(env, MODE=mode), cwd=home,
                                start_new_session=True, stdin=sp.DEVNULL, stdout=log, stderr=log)
                try:
                    yield proc
                    require(proc.wait(timeout=55) == 0, "portable launcher failed to save")
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait(timeout=10)

        @contextmanager
        def guest(proc, setup=False):
            with server.accept()[0] as channel:
                c = Console(proc, Monitor(channel, root), glyphs, screens)
                if not setup:
                    c.wait("Disk passphrase (Enter to power off)", timeout=160 if args.tcg else 50)
                    c.line(phrase)
                    c.wait("Password:", timeout=160 if args.tcg else 50)
                    c.line(password)
                yield c
                if not setup:
                    c.line("off")
                    c.wait("LUKS2 data closed.", timeout=40)

        with launch("online", "--network", "--desktop") as proc:
            with guest(proc, setup=True) as c:
                install(c, args, password, phrase, wait=False)
            with guest(proc) as c:
                wait_frame(c, "desktop", panel, timeout=70 if args.tcg else 18)
                require(snap.exists(), "installation not committed before login")
                check(False)  # Cannot open a live VM even for offline verification.
                click(c, 222)
                wait_frame(c, "foot", terminal, timeout=40 if args.tcg else 12)
                time.sleep(0.5)
                c.line("echo portable >moved-note")
                c.line("net status")
                time.sleep(0.5)
                c.monitor.key("f12")
                c.wait("Returned to the console.", timeout=35)
                c.wait("nixith>")
                require("10.0.2.15/24" in command(c, "net wait"), "missing desktop lease")
                require(command(c, "cat moved-note") == "portable", "terminal did not write the file")
                c.snapshot("before-move")
        require(stat.S_IMODE(snap.stat().st_mode) == 0o600, "wrong permissions")
        check(True)
        print("PASS portable lock, IWC, Foot, restricted DHCP, private XDG snapshot and clean shutdown", flush=True)
        kit = kit.rename(root / "relocated")
        with launch("offline") as proc:
            with guest(proc) as c:
                c.wait("nixith>")
                require("Offline" in command(c, "net status"), "offline boot acquired network")
                require(command(c, "cat moved-note") == "portable", "file lost after moving kit")
                require("generation 1 verified" in command(c, "nit verify"), "package check")
                c.snapshot("after-move")
        check(True)
        workstation_release.verify(kit)
        require(not list(home.iterdir()), "unexpected files in test home")
        print("PASS moved kit, fresh process, LUKS2 re-unlock, saved note, offline packages and pristine kit")


def run(screens, args):
    # Don't execute any copied Python until the package matches local sources.
    workstation_release.verify(args.directory)
    with tempfile.TemporaryDirectory(prefix="nx-hand-", dir="/dev/shm") as folder:
        exercise(Path(folder), screens, args)


if __name__ == "__main__":
    entry(__doc__, run)
