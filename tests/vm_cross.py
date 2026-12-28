#!/usr/bin/env python3
"""Install and run ARM64 packages offline under qemu-user inside a Linux 7.4 x86_64 VM."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import zipfile

from boot import Serial, check as check_image


preview = Path(__file__).resolve().parents[1] / "preview"
native = b"file\t5.48\nqemu-user\t11.1.2\nripgrep\t15.2.0\n"
arm = b"hello\t2.12.3\nripgrep\t15.2.0\n"


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def portable(bundle, generation, work, env):
    """Match the four files of a verified local generation and boot without the tree."""
    check_image(generation)
    members = ("generation.json", "bzImage", "initrd", "nit.lock")
    with zipfile.ZipFile(bundle) as archive:
        require(sorted(archive.namelist()) == sorted((*members, "__main__.py", "vm_runtime.py")),
                archive.namelist())
        for name in members:
            with archive.open(name) as packed, (generation / name).open("rb") as saved:
                require(hashlib.file_digest(packed, "sha256").digest() ==
                        hashlib.file_digest(saved, "sha256").digest(), f"different cross image: {name}")
    env["PATH"] = str(work / "no-tools")
    argv = [sys.executable, "-I", bundle.absolute()]
    check = sp.run([*argv, "--check"], cwd=work, env={**env, "QEMU": str(work / "missing-qemu")},
                   stdin=sp.DEVNULL, capture_output=True, timeout=90)
    require(check.returncode == 0 and b"ARM64 via qemu-user" in check.stdout and
            b"Verified bzImage, initrd, nit.lock" in check.stdout, (check.stdout, check.stderr))
    return argv


def exercise(work, *, tcg, service, bundle, limited=False):
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(qemu, "set QEMU to a local qemu-system-x86_64 executable")
    missing = str(work / "absent")
    env = {"HOME": str(work), "TMPDIR": str(work), "PATH": os.environ["PATH"],
           "QEMU": str(Path(qemu).absolute()), "PYTHONDONTWRITEBYTECODE": "1",
           "ARCHIVES": missing, "METADATA": missing, "NIXITH_CATALOGS": missing,
           "NIT_METADATA_CACHE": missing, "NIT_TREE": missing, "NINIT_TREE": missing}
    generation = Path(os.environ.get("NIXITH_CROSS", preview.parent / "build/cross")).absolute()
    if bundle is not None:
        argv = portable(bundle, generation, work, env)
    else:
        env["NIXITH_CROSS"] = str(generation)
        argv = [preview, "cross"]
    if tcg:
        argv.append("--tcg")
    process = sp.Popen(argv, cwd=work, env=env, start_new_session=True,
                       stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(process)

    def check(cmd, *needles):
        reply = serial.command(cmd, timeout=180)
        for text in needles:
            require(text in reply, (cmd, reply))
        return reply

    def arm_client(action, expected):
        cmd = "arm64 " + action
        if limited:
            # Limit only the package client. The user-mode emulator maps a
            # guest address space of its own when executing the target files.
            cmd = f'(ulimit -v 24576 && test "$(ulimit -v)" = 24576 && exec {cmd})'
        check(cmd, expected)

    def packages(cmd, expected):
        # Exclude the echoed command and require the complete list in order.
        reply = check(cmd)
        require(reply.partition(b"\n")[2].partition(b"__RESULT_0\n")[0] == expected, (cmd, reply))

    try:
        log = serial.wait(b"nixith> ", timeout=240)
        require(b"NIXITH-TTY ninit " in log, log[-1000:])
        serial.wait_boot()
        args = Path(f"/proc/{process.pid}/cmdline").read_bytes().split(b"\0")
        software = tcg or os.uname().machine != "x86_64" or not os.access("/dev/kvm", os.R_OK | os.W_OK)
        require(args[args.index(b"-accel") + 1] == (b"tcg" if software else b"kvm"), args)
        require(args[args.index(b"-m") + 1] == b"1024", args)
        if bundle is not None:
            for option in (b"-kernel", b"-initrd"):
                require(args[args.index(option) + 1].startswith(b"/proc/self/fd/"), args)
        require(b"-nic" in args and args[args.index(b"-nic") + 1] == b"none", args)
        require(not set(args).intersection({b"-netdev", b"-drive", b"-blockdev", b"-fsdev",
                                            b"-virtfs", b"-hda", b"-cdrom", b"-device"}), args)
        check('test "$(uname -r)" = 7.4.0 && test "$(uname -m)" = x86_64 && test "$(cat /proc/1/comm)" = ninit')
        check('test "$(ls /sys/class/net)" = lo && ! ls /sys/block | busybox grep -Ev "^(loop|ram|zram)[0-9]+$"')
        check("! command -v nix && ! command -v nix-daemon && ! command -v hello")
        packages("nit list", native)
        check("file -Lb /profile/bin/rg", b"ELF 64-bit", b"x86-64")
        check("busybox cp /profile/nit.lock /tmp/native.lock && ls /nix/store >/tmp/native.store")
        check("test ! -e /run/arm64 && ! arm64 hello", b"Run arm64 install first.")
        check("nith check /etc/nixith/source/system.nith", b"OK: 5 units")
        check("svc status arm64-hello", b"State: stopped")
        check("arm64 --help", b"svc start arm64-hello")
        check("! arm64 install ignored && ! arm64 file ../hello && ! arm64 /bin/sh")

        # Both the damaged file and its backup are in the guest's private RAM.
        check('for first in /opt/nit-arm64/archives/nar/*; do break; done; test -s "$first"')
        check('busybox mv "$first" /opt/nit-arm64/good && echo broken >"$first"')
        check("! arm64 install", b"invalid zstd stream or NarSize")
        check('test ! -e /run/arm64 && test -z "$(ls -d /run/.nit-install-* 2>/dev/null)"')
        check('busybox mv /opt/nit-arm64/good "$first"')

        if service:
            check("svc start arm64-hello")
            check("cat /run/arm64-prepare.log", b"installed 9 store paths under /run/arm64")
        else:
            arm_client("install", b"installed 9 store paths under /run/arm64")
        check("lock=/run/arm64/profile/nit.lock; busybox cmp /opt/nit-arm64/nit.lock \"$lock\"")
        packages("arm64 list", arm)
        arm_client("verify", b"generation 1 verified, 9 store paths")
        if limited:
            print("ARM64 install and verify: RLIMIT_AS 24 MiB per client", flush=True)
        packages('nit list --system aarch64-linux --lock "$lock"', arm)
        check('! nit list --lock "$lock"', b"lock does not match verified selection")
        check("! nit list --system aarch64-linux", b"--system requires an explicit --lock FILE")
        for program in ("hello", "rg"):
            info = check("arm64 file " + program, b"ELF 64-bit")
            require(b"aarch64" in info.lower(), info)
        if not service:
            check("svc start arm64-hello")
        check("svc status arm64-prepare", b"State: started")
        check("svc status arm64-hello", b"State: started")
        check("cat /run/arm64-hello.log", b"Hello, world!")
        check("arm64 hello", b"\nHello, world!\n")
        check("arm64 rg -N --color=never '^ID=' /etc/os-release", b"\nID=nixith\n")
        check('inode=$(busybox stat -c %i "$lock") && ! arm64 install')
        check('test "$(busybox stat -c %i "$lock")" = "$inode"')
        # A signed selection alone cannot detect an altered executable. The
        # verification and run paths must both reject it until it is restored.
        check("exe=/run/arm64$(busybox readlink /run/arm64/profile/bin/hello); test -x \"$exe\"")
        check('busybox cp -p "$exe" /tmp/original && echo changed >>"$exe"')
        packages("arm64 list", arm)
        check("! arm64 verify", b"existing store path differs")
        check("! arm64 hello", b"existing store path differs")
        check('busybox cp -p /tmp/original "$exe"')
        check("arm64 verify", b"generation 1 verified, 9 store paths")
        packages("nit list", native)
        check("busybox cmp /profile/nit.lock /tmp/native.lock && ls /nix/store | busybox cmp /tmp/native.store -")
        check("rg -N --color=never '^ID=' /etc/os-release", b"\nID=nixith\n")
        check("! command -v hello && test \"$(cat /proc/1/comm)\" = ninit")
        serial.wait_boot()
        serial.send("off")
        output, _ = process.communicate(timeout=90)
        serial.data += output
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in serial.data,
                "unclean shutdown")
        require(not any(work.iterdir()), list(work.iterdir()))
    except BaseException:
        print(serial.data[-2600:].decode(errors="replace"))
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except sp.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
    print("PASS Linux 7.4.0 x86_64 ninit", "TCG" if software else "KVM",
          "via service" if service else "manual", "ARM64 install, tampered archive and binary rejected,"
          " signed lists, AArch64 hello and rg via qemu-user, native profile unchanged")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("run as a normal user")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tcg", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--service", action="store_true", help="let a Nith service install the packages")
    mode.add_argument("--limited", action="store_true", help="restrict manual install and verify to 24 MiB")
    parser.add_argument("--bundle", type=Path, help="check the portable archive against the saved image and boot it")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="nixith cross ") as tmp:
        exercise(Path(tmp).resolve(), tcg=options.tcg, service=options.service, bundle=options.bundle,
                 limited=options.limited)
