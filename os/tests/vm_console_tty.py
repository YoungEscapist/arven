#!/usr/bin/env python3
"""Exercise the standalone NixithOS Next 7.4.0 installer over a private PTY."""

import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import os
from pathlib import Path
import pty
import re
import secrets
import select
import shutil
import signal
import stat
import struct
import subprocess as sp
import sys
import tempfile
import termios
import time
import zipfile

import serial_tui


ROOT = Path(__file__).resolve().parents[1]
MODULES = {
    "__main__.py": "console_tty.py",
    "console_saved.py": "console_saved.py",
    "console_runtime.py": "console_runtime.py",
    "uefi_runtime.py": "uefi_runtime.py",
}
PROMPT = b"nixith> "
CSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
FD_PATH = re.compile(r"/proc/self/fd/[0-9]+")
BOOT_TIMEOUT = 180


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def verify_archive(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), "duplicate ZIP members")
        code_members = {name for name in names if name.endswith((".py", ".pyc", ".pyo"))}
        require(code_members == MODULES.keys(), "unexpected Python code in the archive")
        for member, source in MODULES.items():
            code = (ROOT / "tools" / source).read_bytes()
            require(member in names and archive.getinfo(member).file_size == len(code)
                    and archive.read(member) == code, f"archive code differs from tools/{source}")


def clean(data):
    return CSI.sub(b"", data).replace(b"\r\n", b"\n").replace(b"\r", b"")


def kill_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=10)


def controlling_tty():
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


class Serial:
    def __init__(self, proc, master, password, size):
        self.proc = proc
        self.master = master
        self.password = password
        self.size = size
        self.output = bytearray()
        self.offset = 0

    def exited(self):
        # Keep the group leader unreaped until its process group is cleaned up.
        return os.waitid(os.P_PID, self.proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)

    def read(self, timeout):
        if not select.select([self.master], [], [], timeout)[0]:
            return False
        self.output.extend(os.read(self.master, 65536))
        require(len(self.output) <= 1 << 20, "excessive serial output")
        require(not re.search(rb"\x1b\[8;[0-9;]*t", self.output), "firmware resized the host terminal")
        require(self.password not in clean(self.output), "password echoed on the PTY")
        return True

    def wait(self, marker, step, timeout=30):
        deadline = time.monotonic() + timeout
        while True:
            output = clean(self.output)
            end = output.find(marker, self.offset)
            if end >= 0:
                reply = output[self.offset:end]
                self.offset = end + len(marker)
                return reply
            remaining = deadline - time.monotonic()
            require(remaining > 0, f"timed out waiting for {step}")
            if not self.read(min(remaining, 0.1)):
                require(self.exited() is None, f"launcher exited while waiting for {step}")

    def line(self, value):
        require(os.write(self.master, value + b"\r") == len(value) + 1, "short PTY write")

    def command(self, value, timeout=90):
        self.line(value)
        label = value.decode("ascii")
        self.wait(value + b"\n", f"echo of {label!r}")
        return self.wait(PROMPT, f"completion of {label!r}", timeout).strip()

    def finish(self, interrupt):
        if interrupt:
            require(os.write(self.master, b"\x1d") == 1, "could not interrupt the VM")
        else:
            self.line(b"off")
        deadline = time.monotonic() + 120
        while (status := self.exited()) is None:
            require(time.monotonic() < deadline, "guest did not power off")
            self.read(0.1)
        while self.read(0):
            pass
        require(status.si_code == os.CLD_EXITED and status.si_status == int(interrupt),
                "unexpected launcher shutdown status")
        if interrupt:
            require("не сохранены".encode() in self.output, "missing interrupted session message")


@contextmanager
def launcher(command, work, env, password, *, interrupt=False, size=(40, 120)):
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", *size, 0, 0))
        settings = termios.tcgetattr(slave)
        proc = sp.Popen(command, cwd=work, env=env, stdin=slave, stdout=slave, stderr=slave,
                        start_new_session=True, preexec_fn=controlling_tty)
        try:
            console = Serial(proc, master, password, size)
            yield console
            console.finish(interrupt)
            require(termios.tcgetattr(slave) == settings, "launcher did not restore PTY settings")
        except BaseException:
            kill_group(proc)
            raise
        else:
            proc.wait(timeout=10)
    finally:
        os.close(slave)
        os.close(master)


def audit_qemu(console, *, medium, tcg):
    task = Path(f"/proc/{console.proc.pid}/task/{console.proc.pid}")
    children = (task / "children").read_text().split()
    require(len(children) == 1, "expected one QEMU child")
    pid = int(children[0])
    args = Path(f"/proc/{pid}/cmdline").read_bytes().decode().rstrip("\0").split("\0")

    def values(flag):
        return [arg for option, arg in zip(args, args[1:]) if option == flag]

    require(values("-display") == ["none"] and values("-monitor") == ["none"]
            and values("-nic") == ["none"] and not values("-netdev") and not values("-net"),
            "QEMU exposed a display, monitor or network")
    require(values("-serial") == ["chardev:console"]
            and values("-chardev") == ["stdio,id=console,signal=off"], "expected a single stdio serial port")
    drives = [drive.split(",") for drive in values("-drive")]
    require(len(drives) == (4 if medium else 3), "unexpected QEMU drives")
    for drive in drives:
        backing = [part[5:] for part in drive if part.startswith("file=")]
        require(len(backing) == 1 and FD_PATH.fullmatch(backing[0]), "QEMU drive is backed by a host path")
        fd = backing[0].rsplit("/", 1)[-1]
        link = os.readlink(f"/proc/{pid}/fd/{fd}")
        require(link.startswith("/memfd:") and link.endswith(" (deleted)"), "QEMU drive is not anonymous")
    devices = values("-device")
    require(not any(device.startswith(("usb-", "qemu-xhci", "VGA")) for device in devices),
            "unexpected video or USB device on serial console")
    expected = ["virtio-blk-pci,drive=target,bootindex=2,serial=NX-preview"]
    if medium:
        expected.append("virtio-blk-pci,drive=stick,bootindex=1,serial=NX-installer")
    require([d for d in devices if d.startswith("virtio-blk-pci,")] == expected,
            "unexpected installer or target order")
    sticks = [drive for drive in drives if "id=stick" in drive]
    require(len(sticks) == int(medium) and all("readonly=on" in d for d in sticks),
            "expected the installer medium to be read-only and removed after setup")
    if tcg:
        require(values("-accel") == ["tcg"], "QEMU did not use TCG")
    return pid


def check_snapshot(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_uid == os.getuid() and 0 < info.st_size < (512 << 20),
            "expected a private compressed disk snapshot")


def check_offline(command, work, env, *, saved):
    def tree():
        entries = {}
        for path in [work, *work.rglob("*")]:
            info = path.lstat()
            entries[path] = (info.st_ino, info.st_size, info.st_mode, info.st_mtime_ns, info.st_ctime_ns)
        return entries

    before = tree()
    args = [arg for arg in command if arg != "--tcg"]
    proc = sp.Popen([*args, "--check"], cwd=work, env=env, stdin=sp.DEVNULL,
                    stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True)
    try:
        output, _ = proc.communicate(timeout=90)
    except BaseException:
        kill_group(proc)
        raise
    if saved:
        require(proc.returncode == 0, "offline check rejected the saved VM")
    else:
        require(proc.returncode != 0 and b"no installation saved for VM desk" in output,
                "offline check accepted a missing VM")
    require(tree() == before, "offline check changed the private directory")


def install(console, tcg):
    prompt = b"Disk name, rescan or off > "
    deadline = time.monotonic() + BOOT_TIMEOUT
    while serial_tui.OPEN not in console.output and prompt not in clean(console.output):
        require(time.monotonic() < deadline, "timed out waiting for installer")
        if not console.read(0.1):
            require(console.exited() is None, "launcher exited before installation")
    if serial_tui.OPEN in console.output:
        pid = audit_qemu(console, medium=True, tcg=tcg)
        serial_tui.install(console)
        return pid

    # RC1 and other archived installers use a line-oriented disk prompt.
    disks = console.wait(prompt, "installer disk selection")
    require(re.search(rb"(?m)^\s+vda\s+512 MiB\b", disks), "installer did not see the virtio disk")
    pid = audit_qemu(console, medium=True, tcg=tcg)
    console.line(b"vda")
    console.wait(b"New password: ", "new password", 90)
    console.line(console.password)
    console.wait(b"Confirm password: ", "password confirmation")
    console.line(console.password)
    console.wait(b"Type 'install vda' to write or Enter to cancel > ", "installation confirmation")
    console.line(b"install vda")
    reply = console.wait(b"Installation complete.", "finished installation", 120)
    require(b"Warning:" not in reply and b"Stopped:" not in reply, "installer diagnostics")
    return pid


def login(console, tcg):
    console.wait(b"Password: ", "installed system login", BOOT_TIMEOUT)
    pid = audit_qemu(console, medium=False, tcg=tcg)
    console.line(console.password)
    reply = console.wait(PROMPT, "authenticated shell")
    require(b"Welcome, demo." in reply, "local login failed")
    rows, cols = console.size
    require(console.command(b"busybox stty size") == f"{rows} {cols}".encode(),
            "serial terminal size mismatch")
    return pid


def unmarked(archive, env):
    """Boot the serial image on an ordinary QEMU model, without the launcher marker."""
    sys.path.insert(0, str(ROOT / "tools"))
    import console_tty as app
    with ExitStack() as stack, zipfile.ZipFile(archive) as source:
        hashes, _ = app.inspect(source)
        def copy(key, expected):
            with source.open(key) as data:
                return app.vm.copy_stream(data, key, expected, stack)
        medium = copy(app.vm.DISK, hashes[app.vm.DISK])
        firmware = {key: copy(key, digest) for key, digest in app.vm.FIRMWARE.items()}
        disk = app.console.new_disk(stack)
        cmd, fds = app.command(firmware, medium, disk, tcg=False)
        cmd[0] = env["QEMU"]
        cmd[cmd.index("-smbios")+1] = "type=1,product=NixithTest"
        result = sp.run(cmd, pass_fds=fds, cwd=archive.parent, env=env, input=b"",
                        stdout=sp.PIPE, stderr=sp.STDOUT, timeout=BOOT_TIMEOUT)
        require(not result.returncode and b"requires the NixithOS terminal VM" in result.stdout
                and b"Disk name" not in result.stdout and serial_tui.OPEN not in result.stdout,
                "unmarked VM reached installer or did not shut down")
        expected, actual = hashlib.sha256(), hashlib.sha256()
        zeros = bytes(1 << 20)
        for pos in range(0, app.console.TARGET, len(zeros)):
            expected.update(zeros)
            actual.update(os.pread(disk, len(zeros), pos))
        require(actual.digest() == expected.digest(), "unmarked VM changed the disk")
    print("PASS serial image refused an unmarked VM with all 512 MiB untouched")


def temporary_preview(archive, work, env, password):
    """Cover the project entry point, one-shot storage and a real editor on ttyS0."""
    build = work / "build"
    build.mkdir()
    archive.rename(build / "nixith-installer-tty-7.4.pyz")
    for item in ["preview", "tools/launcher.py", "tools/personal.py",
                 *["tools/" + source for source in MODULES.values()]]:
        dest = work / item
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / item, dest)
    command = [sys.executable, "-B", "./preview", "installer", "--tty"]
    print("Testing the project launcher, micro and a UTF-8 note without a screen", flush=True)
    with launcher(command, work, env, password) as console:
        install(console, False)
        guest = login(console, False)
        require(b"Draft updated" in console.command(b"nixith add micro jq"), "cannot edit the profile")
        require(b"+ micro" in console.command(b"nixith plan"), "missing micro in plan")
        require(b"Package generation 2" in console.command(b"nixith apply"), "apply failed")
        require(console.command(b"jq -n '6 * 7'") == b"42", "jq did not run")
        console.line(b"micro notes.txt")
        console.wait(b"micro notes.txt\n", "editor command")
        console.wait(b"notes.txt", "editor status line", timeout=60)
        note = "NixithOS тест".encode()
        keys = note + b"\x13\x11"
        require(os.write(console.master, keys) == len(keys), "short editor input")
        require(b"Saved" in console.wait(PROMPT, "save and exit micro", timeout=60), "editor did not save")
        require(console.command(b"cat notes.txt") == note, "editor lost UTF-8 text")
        console.line(b"reboot")
        require(login(console, False) == guest, "guest reboot replaced the anonymous disk")
        require(console.command(b"cat notes.txt") == note, "reboot lost the user document")
        require(b"generation 2 verified" in console.command(b"nit verify"), "profile did not persist")
    require([entry.name for entry in build.iterdir()] == ["nixith-installer-tty-7.4.pyz"],
            "one-shot preview left a saved VM on the host")
    print("PASS project launcher, editor, document, reboot, no persistent disk")


def exercise(path, work, qemu, tcg, project):
    verify_archive(path)
    archive = work / path.name
    shutil.copyfile(path, archive)
    verify_archive(archive)
    home = work / "home"
    home.mkdir(mode=0o700)
    env = {"HOME": str(home), "PATH": "", "TMPDIR": str(work), "TERM": "xterm", "LANG": "C.UTF-8",
           "QEMU": str(qemu)}
    command = [sys.executable, "-I", archive, "--vm", "desk"]
    if tcg:
        command.append("--tcg")
    password = secrets.token_hex(16).encode("ascii")
    disk = archive.parent / "tty-vms" / "desk" / "disk.nx"

    if project:
        unmarked(archive, env)
        return temporary_preview(archive, work, env, password)
    check_offline(command, work, env, saved=False)
    print("Installing to an anonymous QEMU disk over ttyS0", flush=True)
    with launcher(command, work, env, password, size=(24, 80)) as console:
        installer_pid = install(console, tcg)
        installed_pid = login(console, tcg)
        require(installed_pid != installer_pid, "expected QEMU to restart without USB")
        require(console.command(b"uname -r") == b"7.4.0", "wrong guest kernel")
        require(console.command(b"cat /proc/1/comm") == b"ninit", "wrong guest system manager")
        require(console.command(b"id") == b"uid=1000(demo) gid=1000(demo)", "wrong login identity")
        require(console.command(b"cat /sys/class/tty/console/active") == b"ttyS0",
                "guest kernel is not using the serial console")
        require(console.command(b"ls /sys/class/net") == b"lo", "guest has a network interface")
        require(not console.command(b"echo after-poweroff >note"), "failed to create home file")
        require(b"Package generation 2  Service generation 2" in console.command(b"nixith apply demo"),
                "profile apply failed")
        require(console.command(b"cat report.log") == b"42", "report did not start")

    check_snapshot(disk)
    check_offline(command, work, env, saved=True)
    snapshot = disk.stat()
    print("Interrupting a running VM with Ctrl+] and verifying its previous snapshot", flush=True)
    with launcher(command, work, env, password, interrupt=True) as console:
        login(console, tcg)
        require(not console.command(b"echo interrupted >note && busybox sync"), "failed to change home file")
    require(os.path.samestat(disk.stat(), snapshot) and disk.stat().st_ctime_ns == snapshot.st_ctime_ns,
            "interrupt replaced the last snapshot")
    print("Reopening the saved VM and rolling back the demo profile", flush=True)
    with launcher(command, work, env, password) as console:
        login(console, tcg)
        require(console.command(b"cat note") == b"after-poweroff", "lost the home file")
        require(console.command(b"cat report.log") == b"42\n42", "report did not run once per boot")
        require(b"Package generation 1  Service generation 1" in console.command(b"nixith rollback"),
                "profile rollback failed")
        require(b"generation 1 verified" in console.command(b"nit verify"), "rolled-back profile failed verification")
    check_snapshot(disk)
    print("PASS serial installation, saved login and profile, rollback, private disk and restored PTY")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path, help="path to nixith-installer-tty-7.4.pyz")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tcg", action="store_true", help="force QEMU software emulation")
    mode.add_argument("--project", action="store_true", help="test the one-shot ./preview installer --tty")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    qemu = Path(os.environ.get("QEMU", ""))
    if not qemu.is_absolute() or not qemu.is_file() or not os.access(qemu, os.X_OK):
        parser.error("set QEMU to an absolute, executable QEMU binary")
    try:
        with tempfile.TemporaryDirectory(prefix="nx-console-tty-", dir="/dev/shm") as directory:
            exercise(args.archive, Path(directory), qemu, args.tcg, args.project)
    except (AssertionError, OSError, sp.SubprocessError, zipfile.BadZipFile) as error:
        # Keep serial output and the generated password out of diagnostics.
        message = "".join(char for char in str(error) if char.isprintable())
        raise SystemExit(f"FAIL {message}") from None


if __name__ == "__main__":
    main()
