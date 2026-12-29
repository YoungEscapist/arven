"""Run the offline Linux 7.4.0 console installer directly in a Linux terminal."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import os
from pathlib import Path
import select
import signal
import subprocess as sp
import sys
import termios
import tty
import zipfile
import zlib

import console_runtime as console
import console_saved as saved
import uefi_runtime as vm


MAGIC = b"nixith-console-tty-1 "
SOURCES = ("__main__.py", "console_runtime.py", "console_saved.py", "uefi_runtime.py")
MANIFEST = "manifest.json"
LIMITS = {**{name: 65536 for name in SOURCES}, MANIFEST: 8192, **vm.SIZES}
ESCAPE = b"\x1d"  # Ctrl+]


def inspect(archive):
    if sorted(archive.namelist()) != sorted(LIMITS):
        raise ValueError("unexpected, repeated or missing archive members")
    for item in archive.infolist():
        name = item.filename
        if (item.orig_filename != name or item.flag_bits & 1
                or item.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
                or not 0 < item.file_size <= LIMITS[name] or item.compress_size > LIMITS[name] + 65536
                or (name in vm.SIZES and item.file_size != vm.SIZES[name])):
            raise ValueError(f"unexpected archive entry: {name}")
    for name in SOURCES:
        archive.read(name)
    raw = archive.read(MANIFEST)
    if archive.comment != MAGIC + hashlib.sha256(raw).hexdigest().encode("ascii"):
        raise ValueError("installer manifest checksum mismatch")
    data, hashes, details = console.parse_manifest(raw, "install")
    if data.get("terminal") != "ttyS0":
        raise ValueError("expected the serial console installer")
    return hashes, details


def dimensions():
    try:
        cols, rows = os.get_terminal_size(0)
    except OSError:
        return 80, 24
    return (min(400, max(cols, 20)) if cols else 80,
            min(160, max(rows, 8)) if rows else 24)


def command(firmware, medium, disk, *, tcg):
    cmd, fds = console.command(firmware, medium, disk, tcg=tcg)
    for device in ("VGA", "usb-kbd,bus=usb.0,port=1"):
        index = cmd.index(device)
        if cmd[index-1] != "-device":
            raise ValueError("unexpected console device")
        del cmd[index-1:index+1]
    cmd[cmd.index("-display")+1] = "none"
    cols, rows = dimensions()
    cmd[cmd.index("-smbios")+1] = f"type=1,product=NixithTty1,serial=NX-{cols}-{rows}"
    cmd += ["-chardev", "stdio,id=console,signal=off", "-serial", "chardev:console"]
    return cmd, fds


class Display:
    """Pass text, cursor movement and styling. Suppress OVMF resize and OSC strings."""
    def __init__(self):
        self.state = "text"
        self.params = bytearray()
        self.alternate = False

    def csi(self, byte):
        if byte in b"hl":
            if self.params == b"?1049":
                self.alternate = byte == ord("h")
                return True
            return self.params == b"?25"
        return (byte in b"@ABCDEFGHJKLMPSTXZadefgmrsu" and len(self.params) <= 64
                and all(ch in b"0123456789;:" for ch in self.params))

    def feed(self, data):
        out = bytearray()
        for byte in data:
            if self.state == "text":
                if byte == 27:
                    self.state = "esc"
                elif byte in (8, 9, 10, 13) or byte >= 32:
                    out.append(byte)
            elif self.state == "esc":
                self.state = "text"
                if byte == ord("["):
                    self.state = "csi"
                    self.params.clear()
                elif byte in b"]P^_X":
                    self.state = "string"
                elif byte in b"78DEM":
                    out.extend((27, byte))
                elif byte in b"()":
                    self.state = "charset"
            elif self.state == "charset":
                self.state = "text"
            elif self.state == "csi":
                if 64 <= byte <= 126:
                    if self.csi(byte):
                        out.extend(b"\x1b[")
                        out.extend(self.params)
                        out.append(byte)
                    self.state = "text"
                elif len(self.params) <= 64:
                    self.params.append(byte)
            elif self.state == "string":
                if byte == 7:
                    self.state = "text"
                elif byte == 27:
                    self.state = "string-escape"
            elif self.state == "string-escape":
                self.state = "text" if byte == 92 else "string"
        return out


def terminal():
    if not os.isatty(0) or not os.isatty(1) or not os.path.samestat(os.fstat(0), os.fstat(1)):
        raise ValueError("use one interactive terminal for input and output, or use --check")


@contextmanager
def raw_terminal(screen):
    terminal()
    original = termios.tcgetattr(0)
    old = {}

    def interrupted(signum, frame):
        raise KeyboardInterrupt

    try:
        for sig in (signal.SIGHUP, signal.SIGTERM):
            old[sig] = signal.signal(sig, interrupted)
        tty.setraw(0, termios.TCSAFLUSH)
        yield
    finally:
        try:
            termios.tcsetattr(0, termios.TCSAFLUSH, original)
        finally:
            for sig, previous in old.items():
                signal.signal(sig, previous)
        if screen.alternate:
            os.write(1, b"\x1b[?1049l")
        os.write(1, b"\x1b[r\x1b[0m\x1b[?25h\r\n")


def interact(cmd, fds):
    """Keep QEMU off the host terminal. Never log keystrokes or guest output."""
    screen = Display()
    pending = bytearray()
    with raw_terminal(screen), sp.Popen(cmd, pass_fds=fds, stdin=sp.PIPE, stdout=sp.PIPE, bufsize=0) as child:
        try:
            while True:
                reading = [child.stdout] if pending else [0, child.stdout]
                ready, writing, _ = select.select(reading, [child.stdin] if pending else [], [])
                if child.stdout in ready:
                    chunk = os.read(child.stdout.fileno(), 16384)
                    if not chunk:
                        break
                    view = memoryview(screen.feed(chunk))
                    while view:
                        view = view[os.write(1, view):]
                if 0 in ready:
                    data = os.read(0, 4096)
                    if not data or ESCAPE in data:
                        raise KeyboardInterrupt
                    pending.extend(data)
                if writing:
                    del pending[:os.write(child.stdin.fileno(), pending)]
            result = child.wait(timeout=10)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    if result:
        raise RuntimeError(f"QEMU exited with status {result}, no snapshot written")


def run(stream, *, check, tcg, name=None):
    if not os.getuid() or not os.geteuid():
        raise ValueError("run as a normal user on Linux")
    if name is not None:
        saved.name_check(name)
    if not check:
        terminal()
    with zipfile.ZipFile(stream) as archive:
        hashes, details = inspect(archive)

        def copy(key, expected, stack):
            with archive.open(key) as source:
                return vm.copy_stream(source, key, expected, stack)

        def image(stack):
            fd = copy(vm.DISK, hashes[vm.DISK], stack)
            vm.check_gpt(fd, console.ids("install", hashes[console.APP]))
            return fd, details

        def boot(medium, disk):
            with ExitStack() as stack:
                fw = {key: copy(key, sha, stack) for key, sha in vm.FIRMWARE.items()}
                cmd, fds = command(fw, medium, disk, tcg=tcg)
                if not check:
                    print("ВМ без сети · выход командой off · аварийный выход Ctrl+] без сохранения", flush=True)
                    interact(cmd, fds)

        if name is not None:
            return saved.session(Path(stream.name).resolve().parent, name, image, boot, check=check, group="tty-vms")
        print(f"NixithOS Next · Linux {vm.VERSION} · ninit · x86-64 UEFI · ttyS0", flush=True)
        with ExitStack() as stack:
            disk = console.new_disk(stack)
            with ExitStack() as stick:
                medium, _ = image(stick)
                if not check:
                    print("Одноразовый диск vda. Укажите временный пароль и подтвердите install vda.", flush=True)
                boot(medium, disk)
                if check:
                    print(f"Verified installer and firmware, SHA-256 {hashes[vm.DISK]}  disk.raw")
                    return 0
            saved.clean(disk, details["esp"])
            print("Загрузка с vda без флешки. Диск исчезнет после off.", flush=True)
            boot(None, disk)
        return 0


def launch(path, *, check, tcg, name):
    """Both the project preview and the standalone file use this entry."""
    try:
        with path.open("rb") as stream:
            return run(stream, check=check, tcg=tcg, name=name)
    except KeyboardInterrupt:
        raise ValueError("ВМ остановлена. Последние изменения не сохранены.") from None
    except (EOFError, termios.error, zipfile.BadZipFile, zlib.error) as error:
        raise ValueError(f"console input: {error}") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify archive and optional saved disk without QEMU")
    mode.add_argument("--tcg", action="store_true", help="use CPU emulation even if KVM is available")
    parser.add_argument("--vm", metavar="NAME", action="append", help="save a named VM alongside this file")
    options = parser.parse_args()
    if options.vm and len(options.vm) != 1:
        parser.error("specify --vm only once")
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11):
        parser.error("Linux and Python 3.11 or newer are required")
    return launch(Path(sys.argv[0]), check=options.check, tcg=options.tcg,
                  name=options.vm[0] if options.vm else None)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(f"console: {error}")
