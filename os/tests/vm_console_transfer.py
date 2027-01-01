#!/usr/bin/env python3
"""Transfer a console alpha VM and verify saved files, profile and local credentials."""

import argparse
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

from vm_console_tty import (
    BOOT_TIMEOUT, PROMPT, audit_qemu, check_offline, check_snapshot, clean,
    install, launcher, login, require, verify_archive,
)


ARCHIVE = "nixith-installer-tty-7.4.pyz"
SNAPSHOT = Path("tty-vms/desk/disk.nx")
NOTE = b"saved before transfer"
GENERATION_2 = b"Package generation 2  Service generation 2"
GENERATION_1 = b"Package generation 1  Service generation 1"


def fingerprint(path):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").digest()
        info = os.fstat(stream.fileno())
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns, digest


def environment(work, home, qemu):
    home.mkdir(mode=0o700)
    return {"HOME": str(home), "PATH": "", "TMPDIR": str(work), "TERM": "xterm",
            "LANG": "C.UTF-8", "QEMU": str(qemu)}


def command(work):
    return [sys.executable, "-I", work / ARCHIVE, "--vm", "desk"]


@contextmanager
def private_console(work, env, password, other_password):
    console = None
    try:
        with launcher(command(work), work, env, password) as console:
            yield console
    finally:
        if console is not None:
            output = clean(console.output)
            require(password not in output and other_password not in output, "password echoed on the PTY")


def account_option(console, option):
    console.wait(b"Password: ", "installed system login", BOOT_TIMEOUT)
    console.line(b"")
    console.wait(b"Choice > ", "account menu")
    console.line(option)
    console.wait(b"Current password: ", "hidden current-password prompt")


def rejected(console, password):
    console.line(password)
    reply = console.wait(b"Login failed.", "password rejection")
    require(PROMPT not in reply, "rejected password reached the shell")


def reboot(console):
    console.line(b"reboot")
    console.wait(b"Arven Linux shutdown complete.", "guest reboot", timeout=60)


def exercise(directory, qemu):
    source = directory / ARCHIVE
    verify_archive(source)
    first, second = (secrets.token_hex(16).encode("ascii") for _ in range(2))
    require(first != second, "generated identical passwords")

    with tempfile.TemporaryDirectory(prefix="nx-console-transfer-", dir="/dev/shm") as directory:
        work = Path(directory)
        staging = work / "staging"
        staging.mkdir(mode=0o700)
        shutil.copyfile(source, staging / ARCHIVE)
        verify_archive(staging / ARCHIVE)
        env = environment(staging, work / "staging-home", qemu)

        print("Installing and saving a terminal VM", flush=True)
        with private_console(staging, env, first, second) as console:
            install(console, False)
            login(console, False)
            require(GENERATION_2 in console.command(b"nixith apply demo"), "demo profile did not apply")
            require(console.command(b"cat report.log") == b"42", "report did not start")
            require(not console.command(b"echo " + NOTE + b" >note"), "could not write the home file")

        original_disk = staging / SNAPSHOT
        check_snapshot(original_disk)
        original = {path: fingerprint(staging / path) for path in (ARCHIVE, SNAPSHOT)}

        restored = work / "Перенос консоли"
        for folder in (restored, restored / SNAPSHOT.parent.parent, restored / SNAPSHOT.parent):
            folder.mkdir(mode=0o700)
            require(stat.S_IMODE(folder.stat().st_mode) == 0o700, "expected private transfer directories")
        for path in original:
            shutil.copyfile(staging / path, restored / path)
        disk = restored / SNAPSHOT
        disk.chmod(0o600)
        check_snapshot(disk)
        require(all(fingerprint(restored / path)[-1] == info[-1] for path, info in original.items()),
                "the transferred files differ from staging")
        env = environment(restored, work / "restored-home", qemu)
        check_offline(command(restored), restored, dict(env, QEMU=str(work / "no-qemu")), saved=True)

        print("Checking safe login and changing the password on the transferred VM", flush=True)
        with private_console(restored, env, first, second) as console:
            account_option(console, b"safe")
            audit_qemu(console, medium=False, tcg=False)
            rejected(console, second)
            account_option(console, b"safe")
            console.line(first)
            reply = console.wait(PROMPT, "authenticated safe profile")
            require(b"Temporary profile. Saved services were skipped." in reply, "safe login failed")
            require(console.command(b"cat note") == NOTE, "safe login lost the home file")
            require(b"report" not in console.command(b"nixith ps"), "saved service ran in safe mode")
            require(console.command(b"cat report.log") == b"42", "report ran during safe boot")

            reboot(console)
            account_option(console, b"passwd")
            console.line(first)
            console.wait(b"New password: ", "new password")
            console.line(second)
            console.wait(b"Confirm password: ", "password confirmation")
            console.line(second)
            require(b"Password changed." in console.wait(PROMPT, "shell after password change"),
                    "password change failed")
            require(console.command(b"cat report.log") == b"42\n42", "saved profile did not resume")

            reboot(console)
            console.wait(b"Password: ", "login after password change", BOOT_TIMEOUT)
            rejected(console, first)
            console.password = second
            login(console, False)

        print("Reopening the saved copy with the new password and rolling back demo", flush=True)
        with private_console(restored, env, second, first) as console:
            login(console, False)
            require(console.command(b"cat note") == NOTE, "the transferred home file did not persist")
            require(GENERATION_2 in console.command(b"nixith status"), "transferred profile did not persist")
            require(GENERATION_1 in console.command(b"nixith rollback"), "demo profile rollback failed")
            require(b"generation 1 verified" in console.command(b"nit verify"), "rollback verification failed")
            require(console.command(b"cat note") == NOTE, "rollback changed the home file")

        check_snapshot(disk)
        require(all(fingerprint(staging / path) == info for path, info in original.items()),
                "the original staging files changed")
    print("PASS VM transfer, read-only check, safe login, persisted password, home file and profile rollback")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path, help="directory containing the verified console alpha zipapp")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    qemu = Path(os.environ.get("QEMU", ""))
    if not qemu.is_absolute() or not qemu.is_file() or not os.access(qemu, os.X_OK):
        parser.error("set QEMU to an absolute, executable QEMU binary")
    os.umask(0o077)
    try:
        exercise(args.directory, qemu)
    except (AssertionError, OSError, sp.SubprocessError, zipfile.BadZipFile) as error:
        # Keep serial output and both passwords out of diagnostics.
        message = "".join(char for char in str(error) if char.isprintable())
        raise SystemExit(f"FAIL {message}") from None


if __name__ == "__main__":
    main()
