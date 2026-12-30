"""NixithOS Next Source Lab. Offline user session on Linux 7.4.0 with ninit."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess as sp
import sys
import zipfile
import zlib

import arm64_runtime as arm
import personal
import portable
import vm_runtime as x86

X86 = "x86_64-linux"
SYSTEMS = (X86, arm.TARGET)
EXAMPLES = ("variant", "component")
SELECTIONS = ("off", "on")
KERNEL = {X86: "bzImage", arm.TARGET: "Image"}
SCRIPTS = ("__main__.py", "arm64_runtime.py", "vm_runtime.py", "portable.py", "personal.py")
MAX_CHOICE = 65536
MAX_LOCK = 256 << 10
LIMITS = dict.fromkeys(SCRIPTS, 65536)
for platform in SYSTEMS:
    LIMITS[f"{platform}/{KERNEL[platform]}"] = 64 << 20
    for example in EXAMPLES:
        LIMITS[f"{platform}/{example}.cpio"] = 128 << 20
        for flag in SELECTIONS:
            LIMITS[f"{platform}/{example}/{flag}.nxsrc"] = MAX_CHOICE
            LIMITS[f"{platform}/{example}/{flag}.lock"] = MAX_LOCK
INDEX = "source-lab.json"
VERSION = "nixith-source-lab-2"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def manifest(rows):
    return (json.dumps({"format": VERSION, "kernel": "7.4.0", "user": 1000, "files": rows},
                       sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def validate(archive):
    items = archive.infolist()
    allowed = {**LIMITS, INDEX: 16384}
    check(len(items) == len(allowed) and {i.filename for i in items} == allowed.keys(),
          "unexpected Source Lab archive contents")
    for item in items:
        check(0 < item.file_size <= allowed[item.filename] and item.flag_bits & 1 == 0
              and item.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED), "unsupported archive entry")
    raw = archive.read(INDEX)
    meta = json.loads(raw)
    check(isinstance(meta, dict) and isinstance(meta.get("files"), dict), "bad lab index")
    rows = meta["files"]
    check(rows.keys() == LIMITS.keys() and manifest(rows) == raw, "bad lab format or non-canonical index")
    for name, digest in rows.items():
        check(isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest), "bad checksum")
    projects, locks = {}, {}
    for name in LIMITS:
        if name not in SCRIPTS and not name.endswith((".nxsrc", ".lock")):
            continue
        data = archive.read(name)
        check(hashlib.sha256(data).hexdigest() == rows[name], f"checksum mismatch for {name}")
        if name in SCRIPTS:
            continue
        platform, example, filename = name.split("/")
        choice, suffix = filename.split(".")
        key = platform, example, choice
        if suffix == "nxsrc":
            check(data.startswith(f"nixith-source-export-1\t{platform}\n".encode("ascii")),
                  "unexpected source export platform")
            projects[key] = data
        else:
            check_lock(data, *key)
            locks[key] = data
    check(projects.keys() == locks.keys() and len(set(projects.values())) == len(set(locks.values())) == 8,
          "expected eight distinct source choices and build locks")
    return rows, projects, locks


def check_lock(data, platform, example, choice):
    # Detect accidental substitution during packaging. The guest regenerates
    # the complete selection from signed inputs when a lock is required.
    package, flag = ("xxd-render", "c_array") if example == "variant" else ("xxd-include", "header")
    lines = data.decode("ascii").splitlines()
    header = lines[0].split("\t") if lines else []
    check(len(header) == 7 and header[0] == "nit-build-lock-v1"
          and header[4:] == [platform, platform, package] and data.endswith(b"\n")
          and [row for row in lines if row.startswith("flag\t")] == [f"flag\t{flag}\t{int(choice == 'on')}"]
          and [row for row in lines if row.startswith("binary\t")] == ["binary\thello"],
          "wrong build lock for the selected project")


def require_lock(path, expected):
    with personal.directory(path.parent) as parent:
        actual = personal.read(parent, path.name, MAX_LOCK)
    check(actual == expected, "build lock mismatch for the selected project")


def load(archive, rows, stack, platform, example):
    result = []
    for name in (f"{platform}/{KERNEL[platform]}", f"{platform}/{example}.cpio"):
        fd, path = portable.memory(archive, name, stack)
        check(x86.sha(path) == rows[name], f"checksum mismatch for {name}")
        result.append((fd, path))
    (_, kernel), (_, initrd) = result
    if platform == arm.TARGET:
        arm.kernel_check(kernel)
    else:
        check(x86.kernel_version(kernel) == "7.4.0", "Linux 7.4.0 required")
    arm.initrd_check(initrd)
    return tuple(fd for fd, _ in result), kernel, initrd


def command(platform, kernel, initrd, software, saving, selected):
    if platform == arm.TARGET:
        cmd = arm.qemu(kernel, initrd, interactive=True, software=software)
    else:
        cmd = x86.qemu(kernel, initrd, interactive=True, software=software)
        cmd += ["-smbios", "type=1,product=NixithSourceLab1"]
    options = " nixith.source-test=1"
    if saving:
        options += " nixith.source-save=1"
    if selected:
        check(selected in SELECTIONS, "unsupported project")
        options += " nixith.choice=" + selected
    cmd[cmd.index("-append") + 1] += options
    for option, value in (("-nic", "none"), ("-display", "none"), ("-serial", "chardev:tty"),
                          ("-chardev", "stdio,id=tty,signal=off")):
        check(cmd.count(option) == 1 and cmd[cmd.index(option) + 1] == value, "offline serial guest required")
    check(not set(cmd).intersection({"-drive", "-virtfs", "-fsdev", "-device", "-blockdev",
                                     "-netdev", "-hda", "-qmp", "-monitor"}), "unexpected QEMU device")
    return cmd


def choose(options, data):
    if options.load:
        path = options.load
        with personal.directory(path.parent) as parent:
            info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "expected a regular single-link project")
            raw = personal.read(parent, path.name, MAX_CHOICE)
        matches = [key for key, value in data.items() if raw == value]
        check(len(matches) == 1, "the project must match a verified choice from this lab")
        platform, example, selected = matches[0]
        check(options.system in (None, platform) and options.example in (None, example),
              "the project belongs to a different architecture or example")
        return platform, example, selected
    native = "aarch64-linux" if os.uname().machine == "aarch64" else X86
    return options.system or native, options.example or "variant", None


def vacant(parent, name):
    check(name not in ("", ".", "..") and "/" not in name, "choose a new filename")
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise FileExistsError("choose a new output file, existing names are never replaced")


def publish(parent, name, payload):
    """The guest can choose a verified template, never a path or arbitrary output."""
    vacant(parent, name)
    stage = ".nixith-choice-" + secrets.token_hex(16)
    fd = os.open(stage, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        folder = Path(f"/proc/self/fd/{parent}")
        personal.publish(folder / stage, folder / name)
    except BaseException:
        os.unlink(stage, dir_fd=parent)
        raise
    os.fsync(parent)


class Decision:
    """Observe bounded serial lines. Ignore user data and never evaluate it."""

    def __init__(self):
        self.rest = b""
        self.choice = None
        self.shutdown = False
        self.invalid = False

    def feed(self, chunk):
        lines = (self.rest + chunk).split(b"\n")
        # A long terminal line can never be a control record.
        self.rest = lines.pop()
        if len(self.rest) > 128:
            self.rest = b"!" * 129
        for line in lines:
            line = line.removesuffix(b"\r")
            if line == b"NIXITH-SHUTDOWN":
                self.invalid |= self.shutdown
                self.shutdown = True
            if line.startswith(b"NIXITH-CHOICE"):
                self.invalid |= self.shutdown or self.choice is not None
                if line in (b"NIXITH-CHOICE on", b"NIXITH-CHOICE off"):
                    self.choice = line.split()[1].decode("ascii")
                else:
                    self.invalid = True

    def result(self):
        check(self.shutdown and not self.invalid and not self.rest.startswith(b"NIXITH-CHOICE"),
              "no confirmed clean shutdown or ambiguous choice, no file saved")
        return self.choice


def watch(cmd, fds):
    decision = Decision()
    with sp.Popen(cmd, pass_fds=fds, stdout=sp.PIPE) as process:
        try:
            while chunk := os.read(process.stdout.fileno(), 16384):
                decision.feed(chunk)
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
        except BaseException:
            process.terminate()
            raise
        check(process.wait() == 0, "QEMU failed, no choice saved")
    return decision.result()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="verify both architectures without running a VM")
    parser.add_argument("--system", action=personal.Once, choices=SYSTEMS)
    parser.add_argument("--example", action=personal.Once, choices=EXAMPLES)
    parser.add_argument("--tcg", action="store_true", help="use CPU emulation")
    parser.add_argument("--load", type=Path, action=personal.Once, metavar="FILE", help="import as received, without applying")
    parser.add_argument("--save", type=Path, action=personal.Once, metavar="NEW_FILE", help="allow keep NAME at clean shutdown")
    parser.add_argument("--print-build-lock", action="store_true", help="print the lock for --load FILE without starting QEMU")
    parser.add_argument("--require-build-lock", type=Path, action=personal.Once, metavar="FILE",
                        help="require the lock to match the imported project before starting QEMU")
    args = parser.parse_args()
    if (args.print_build_lock or args.require_build_lock) and not args.load:
        parser.error("build lock options require --load FILE")
    if args.print_build_lock and (args.save or args.tcg):
        parser.error("--print-build-lock does not start a VM")
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11) or not os.getuid() or not os.geteuid():
        parser.error("use Linux, Python 3.11+ and a regular account")
    if args.check and any((args.system, args.example, args.load, args.save, args.tcg)):
        parser.error("--check is a separate operation")
    with ExitStack() as stack:
        with zipfile.ZipFile(sys.argv[0]) as archive:
            rows, data, locks = validate(archive)
            if args.check:
                for platform in SYSTEMS:
                    for example in EXAMPLES:
                        with ExitStack() as current:
                            load(archive, rows, current, platform, example)
                        print("Verified", platform, example, "Linux 7.4.0, ninit, UID 1000")
                return
            platform, example, selected = choose(args, data)
            if selected:
                lock = locks[platform, example, selected]
                if args.require_build_lock:
                    require_lock(args.require_build_lock, lock)
                if args.print_build_lock:
                    sys.stdout.buffer.write(lock)
                    sys.stdout.buffer.flush()
                    return
            parent = None
            if args.save:
                parent = stack.enter_context(personal.directory(args.save.parent))
                vacant(parent, args.save.name)
            fds, kernel, initrd = load(archive, rows, stack, platform, example)
        cmd = command(platform, kernel, initrd, args.tcg, parent is not None, selected)
        if not shutil.which(cmd[0]):
            parser.error(f"install {cmd[0]} or select a local QEMU executable")
        print(f"NixithOS Next · Linux 7.4.0 · {platform} · {example} · {cmd[cmd.index('-accel') + 1]}")
        print("Offline VM. Type commands for help or off to exit. Temporary files disappear at shutdown.", flush=True)
        if parent is None:
            for fd in fds:
                os.set_inheritable(fd, True)
            os.execvp(cmd[0], cmd)
        flag = watch(cmd, fds)
        if flag:
            publish(parent, args.save.name, data[platform, example, flag])
            print("Saved one verified source project.")
        else:
            print("No project queued. Nothing saved.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error, KeyboardInterrupt) as error:
        sys.exit(f"nixith-source: {error}")
