#!/usr/bin/env python3
"""Boot the standalone Source Lab, save one allowed choice and import it on a fresh machine."""
import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import zipfile

from boot import Serial
import source_console as app
from vm_universal import require, root

PROMPT = b"source> "


def session(command, work, platform, kind, tcg, *, restore=False):
    key, emulator = (("QEMU_AARCH64", app.arm.local_qemu(root)) if platform == app.arm.TARGET
                     else ("QEMU", os.environ.get("QEMU", "qemu-system-x86_64")))
    binary = shutil.which(emulator)
    require(binary, f"set {key} to the local emulator")
    env = {"PATH": os.environ["PATH"], "HOME": str(work), key: str(Path(binary).absolute()), "LC_ALL": "C"}
    flags = ["--tcg"] if tcg else []
    if restore:
        flags.extend(["--load", "my choice.nxsrc", "--save", "cancelled"])
    else:
        flags.extend(["--system", platform, "--example", kind, "--save", "my choice.nxsrc"])
    proc = sp.Popen([*command, *flags], cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)

    def check(cmd, expected=None):
        serial.send(cmd + r"""; printf '\n__RESULT_%s\n' "$?" """)
        output = serial.wait(PROMPT, 90)
        require(b"\n__RESULT_0\n" in output and (not expected or expected in output), output)
        return output

    def selected(enabled):
        flag = "c_array" if kind == "variant" else "header"
        check("show", f"{flag} = {str(enabled).lower()}".encode())
        check('test "$(hello --greeting=Nixith)" = Nixith')
        if kind == "variant":
            check("xxd-render /home/demo/input output && busybox cmp output converted")
            if not enabled:
                check('test "$(cat converted)" = 4e69786974680a')
            else:
                check("busybox grep -q 'input_len = 7;' converted")
        elif enabled:
            check("busybox grep -q 'input_len = 7;' rendered.h")
            check("svc status render-header", b"State: started")
        else:
            check("test ! -e rendered.h && ! command -v xxd-header")
        check('test "$(svc snapshot | busybox awk \'$1=="worker"{print $3}\')" = "$worker"')

    try:
        log = serial.wait(PROMPT, timeout=160)
        require(b"NIXITH-SOURCE ready" in log and platform.encode() in log and b"Linux 7.4.0" in log, log)
        if tcg:
            require(b"tcg" in log, log)
        check('test "$(id -u)" = 1000 && test "$(cat /proc/1/comm)" = ninit')
        check("busybox grep -q '^NoNewPrivs:[[:space:]]*1$' /proc/self/status")
        check('test "$(busybox ls /sys/class/net)" = lo && test ! -e /dev/vda && test ! -w /run/ninitctl')
        check("commands", b"nixith save-source mine")
        check("nixith status", b"Package generation 1  Service generation 1")
        check('worker=$(svc snapshot | busybox awk \'$1=="worker"{print $3}\') && test "$worker" -gt 1')
        check("test ! -e converted && test ! -e /bin/profile-check")
        if not restore:
            check("nixith plan --options off.nith", b"+ hello")
            check("nixith apply --options off.nith", b"Package generation 2  Service generation 2")
            selected(False)
            check("nixith apply --options on.nith", b"Package generation 3  Service generation 3")
            selected(True)
            check("nixith save-source sample")
            check("nixith export-source sample >sample.nxsrc && nixith import-source copy sample.nxsrc")
            check("keep copy", b"Queued choice on")
            check("nixith rollback", b"Package generation 2  Service generation 2")
            selected(False)
            require(not any(work.iterdir()), "saved before clean shutdown")
        else:
            require(b"Imported /home/demo/sources/received" in log, log)
            check("nixith plan --project received", b"+ hello")
            check("test ! -e converted && ! command -v hello")
            check("nixith apply --project received", b"Package generation 2  Service generation 2")
            selected(True)
            check("keep received", b"Queued choice on")
            check("keep --cancel", b"Save cancelled")
            check("nixith rollback", b"Package generation 1  Service generation 1")
            check("test ! -e converted && ! command -v hello")
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output
                and b"Kernel panic" not in serial.data + output, output[-1000:])
        require((b"No project queued." if restore else b"Saved one verified source project.") in output, output)
        require({p.name for p in work.iterdir()} == {"my choice.nxsrc"}, "unexpected host output")
    except BaseException:
        sys.stderr.buffer.write(serial.data[-1900:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)


def default_console(command, work):
    """Use the archive's direct exec path, without prior permission to write anything."""
    proc = sp.Popen(command, cwd=work, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        log = serial.wait(PROMPT, 160)
        require(b"NIXITH-SOURCE ready" in log and b"xxd-render" in log, log)
        argv = Path(f"/proc/{proc.pid}/cmdline").read_bytes().split(b"\0")
        require(argv[argv.index(b"-nic") + 1] == b"none" and b"-nodefaults" in argv, argv)
        require(not set(argv).intersection({b"-drive", b"-netdev", b"-device", b"-fsdev",
                                          b"-blockdev", b"-virtfs", b"-hda", b"-cdrom"}), argv)
        serial.send("keep mine; echo __RC_$?")
        message = serial.wait(PROMPT, 25)
        require(b"Start Source Lab with --save" in message and b"__RC_2\n" in message, message)
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output and not any(work.iterdir()), output)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    print("PASS default console, no disk or network, no host files without --save", flush=True)


def exercise(args):
    command = [sys.executable, "-I", str(args.archive.resolve(strict=True))]
    with zipfile.ZipFile(args.archive) as archive:
        _, allowed = app.validate(archive)
    if not args.system and not args.example and not args.tcg:
        with tempfile.TemporaryDirectory(prefix="source-default-") as path:
            default_console(command, Path(path))
    for system in ([args.system] if args.system else app.SYSTEMS):
        for kind in ([args.example] if args.example else app.EXAMPLES):
            with tempfile.TemporaryDirectory(prefix="source-console-") as path:
                work = Path(path)
                session(command, work, system, kind, args.tcg)
                output = work / "my choice.nxsrc"
                original = output.read_bytes()
                require(original == allowed[system, kind, "on"] and output.stat().st_mode & 0o7777 == 0o600,
                        "unexpected exported choice")
                print("PASS", system, kind, "two first activations, rollback, private export", flush=True)
                for flags in (["--save", output.name], ["--load", output.name, "--example",
                              "variant" if kind == "component" else "component"]):
                    result = sp.run([*command, *flags], cwd=work, stdin=sp.DEVNULL,
                                    stdout=sp.PIPE, stderr=sp.STDOUT, timeout=10)
                    require(result.returncode == 1 and b"nixith-source:" in result.stdout, result.stdout)
                session(command, work, system, kind, args.tcg, restore=True)
                require(original == output.read_bytes(), "stored choice modified")
                print("PASS", system, kind, "restore, worker PID, cancellation and no overwrite", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--system", choices=app.SYSTEMS)
    parser.add_argument("--example", choices=app.EXAMPLES)
    parser.add_argument("--tcg", action="store_true")
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary account")
    exercise(parser.parse_args())
