#!/usr/bin/env python3
"""Upgrade a saved terminal VM from RC1 and verify the copy across two boots."""

import argparse
import os
from pathlib import Path
import secrets
import shutil
import subprocess as sp
import sys
import tempfile
import zipfile

from vm_console_transfer import ARCHIVE, GENERATION_1, GENERATION_2, SNAPSHOT, environment, fingerprint
from vm_console_tty import MODULES, ROOT, check_snapshot, install, kill_group, launcher, login, require, verify_archive


NOTE = b"saved before upgrade"
DESTINATION = SNAPSHOT.parent.parent / "upgraded" / SNAPSHOT.name


def preview(name):
    return [sys.executable, "-B", "./preview", "installer", "--tty", "--vm", name]


def offline(command, work, env):
    proc = sp.Popen(command, cwd=work, env=dict(env, QEMU=str(work / "no-qemu")), stdin=sp.DEVNULL,
                    stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True)
    try:
        output, _ = proc.communicate(timeout=90)
    except BaseException:
        kill_group(proc)
        raise
    return proc.returncode, output


def tree(work):
    entries = {}
    for path in [work, *work.rglob("*")]:
        info = path.lstat()
        entries[path] = (info.st_ino, info.st_size, info.st_mode, info.st_mtime_ns, info.st_ctime_ns)
    return entries


def exercise(old, new, work, qemu):
    require(old.is_file(), f"expected an RC1 archive at {old}")
    require(new.is_file(), f"expected a current archive at {new}")
    build = work / "build"
    build.mkdir()
    archive = build / ARCHIVE
    shutil.copyfile(old, archive)
    modules = work / "tools"
    modules.mkdir()
    for name in ("launcher.py", "personal.py", "console_kit.py", "console_upgrade.py", *MODULES.values()):
        shutil.copyfile(ROOT / "tools" / name, modules / name)
    shutil.copyfile(ROOT / "preview", work / "preview")
    password = secrets.token_hex(16).encode("ascii")
    env = environment(work, work / "home", qemu)
    source = build / SNAPSHOT
    destination = build / DESTINATION
    desk = preview("desk")
    upgraded = preview("upgraded")
    upgrade = [*upgraded, "--upgrade-from", "desk"]

    print("Installing RC1 through the current VirtIO launcher", flush=True)
    with launcher(desk, work, env, password) as console:
        install(console, False)
        login(console, False)
        require(console.command(b"id") == b"uid=1000(demo) gid=1000(demo)", "wrong RC1 login identity")
        require(console.command(b"ls /sys/class/net") == b"lo", "RC1 has a network interface")
        require(console.command(b"busybox test ! -e note && echo absent") == b"absent",
                "note already existed on RC1")
        require(not console.command(b"echo " + NOTE + b" >note"), "could not write the home file")
        require(GENERATION_2 in console.command(b"nixith apply demo"), "RC1 demo profile did not apply")
        packages = console.command(b"nit list")
        require([row.split()[0] for row in packages.splitlines()] == [b"hello", b"jq", b"ripgrep"],
                "unexpected RC1 package selection")
        require(console.command(b"cat report.log") == b"42", "RC1 report did not start")

    check_snapshot(source)
    original = fingerprint(source)
    code, _ = offline([*desk, "--check"], work, env)
    require(code == 0, "RC1 rejected its saved VM")
    shutil.copyfile(new, archive)
    verify_archive(archive)

    print("Checking the migration offline, then creating a separate VM", flush=True)
    before = tree(work)
    code, output = offline([*desk, "--check"], work, env)
    require(code != 0 and b"original installer build" in output, "current launcher accepted the RC1 VM")
    require(tree(work) == before, "the rejected check changed the workspace")
    code, _ = offline([*upgrade, "--check"], work, env)
    require(code == 0, "offline migration check rejected the RC1 VM")
    require(tree(work) == before and not destination.parent.exists(),
            "offline migration check wrote to the workspace")
    require(fingerprint(source) == original, "offline checks changed the RC1 snapshot")

    code, _ = offline(upgrade, work, env)
    require(code == 0, "offline migration failed")
    check_snapshot(destination)
    migrated = fingerprint(destination)
    require(migrated[:2] != original[:2], "migration did not create an independent snapshot")
    require(fingerprint(source) == original, "migration changed the RC1 snapshot")

    before = tree(work)
    code, _ = offline(upgrade, work, env)
    require(code != 0, "migration accepted an existing destination")
    require(tree(work) == before and fingerprint(destination) == migrated, "repeat migration changed the workspace")
    code, _ = offline([*upgraded, "--check"], work, env)
    require(code == 0, "offline check rejected the migrated snapshot or EFI partition")
    require(tree(work) == before, "checking the migrated VM changed the workspace")

    print("Booting the migrated VM with the RC1 password and rolling back the demo profile", flush=True)
    with launcher(upgraded, work, env, password) as console:
        login(console, False)
        require(console.command(b"ls /sys/class/net") == b"lo", "migrated VM has a network interface")
        require(console.command(b"cat note") == NOTE, "migration lost the home file")
        require(GENERATION_2 in console.command(b"nixith status"), "migration lost the active profile")
        require(console.command(b"nit list") == packages, "migration changed the installed packages")
        require(console.command(b"cat report.log") == b"42\n42", "report did not run once after migration")
        require(GENERATION_1 in console.command(b"nixith rollback"), "profile rollback failed")

    with launcher(upgraded, work, env, password) as console:
        login(console, False)
        require(console.command(b"cat note") == NOTE, "rollback changed the home file")
        require(console.command(b"cat report.log") == b"42\n42", "report ran after rollback")
        require(GENERATION_1 in console.command(b"nixith status"), "rollback did not persist across shutdown")
        require(b"generation 1 verified" in console.command(b"nit verify"), "rolled-back profile failed verification")

    check_snapshot(destination)
    require(fingerprint(source) == original, "the original RC1 snapshot changed")
    print("PASS offline VM upgrade, original snapshot, login, home, packages, services and rollback")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--old", type=Path, default=ROOT / "build" / "console-rc1" / ARCHIVE,
                        help="RC1 installer zipapp (default: build/console-rc1/" + ARCHIVE + ")")
    parser.add_argument("--new", type=Path, default=ROOT / "build" / ARCHIVE,
                        help="current installer zipapp (default: build/" + ARCHIVE + ")")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    qemu = Path(os.environ.get("QEMU", ""))
    if not qemu.is_absolute() or not qemu.is_file() or not os.access(qemu, os.X_OK):
        parser.error("set QEMU to an absolute, executable QEMU binary")
    os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix="nx-console-upgrade-", dir="/dev/shm") as directory:
            exercise(args.old, args.new, Path(directory), qemu)
    except (AssertionError, OSError, sp.SubprocessError, zipfile.BadZipFile) as error:
        # Keep serial output and the generated password out of diagnostics.
        message = "".join(char for char in str(error) if char.isprintable())
        raise SystemExit(f"FAIL {message}") from None


if __name__ == "__main__":
    main()
