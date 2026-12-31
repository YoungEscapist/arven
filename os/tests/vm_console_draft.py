#!/usr/bin/env python3
"""Exercise offline draft export from a private NixithOS Next installer VM."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess as sp
import tempfile
import zipfile

from vm_console_transfer import ARCHIVE, GENERATION_1, SNAPSHOT, environment, fingerprint
from vm_console_tty import ROOT, check_snapshot, install, launcher, login, require, verify_archive
from vm_console_upgrade import offline, preview, tree


PROFILE = b"/home/demo/profile.nith"
COMMENT = "# черновик".encode("utf-8")
NOTE = b"private note outside the profile"


def copy_project(work, archive):
    build = work / "build"
    build.mkdir()
    project_archive = build / ARCHIVE
    shutil.copyfile(archive, project_archive)
    verify_archive(project_archive)
    shutil.copyfile(ROOT / "preview", work / "preview")
    modules = work / "tools"
    modules.mkdir()
    for path in (ROOT / "tools").glob("*.py"):
        if stat.S_ISREG(path.lstat().st_mode):
            shutil.copyfile(path, modules / path.name)
    return build


def profile_digest(console):
    digest, _, path = console.command(b"busybox sha256sum " + PROFILE).partition(b"  ")
    require(re.fullmatch(rb"[0-9a-f]{64}", digest) and path == PROFILE,
            "could not hash the guest draft")
    return digest


def check_draft(console):
    plan = console.command(b"nixith plan")
    require(b"+ jq" in plan and b"+ tree" in plan, "the plan is missing the draft packages")
    require(GENERATION_1 in console.command(b"nixith status"), "the draft was applied")


def exercise(archive, work, qemu, debugfs):
    build = copy_project(work, archive)
    env = environment(work, work / "home", qemu)
    env.update(PATH=str(debugfs.parent), PYTHONDONTWRITEBYTECODE="1")
    password = secrets.token_hex(16).encode("ascii")
    source = build / SNAPSHOT
    output = work / "export"
    output.mkdir()
    destination = output / "draft.nith"
    desk = preview("desk")
    export = [*desk, "--save-config", destination.relative_to(work)]

    print("Installing a private VM and editing its draft", flush=True)
    with launcher(desk, work, env, password) as console:
        install(console, False)
        login(console, False)
        require(not console.command(b"umask 077; echo " + NOTE + b" >private.note"),
                "could not write the private note")
        require(console.command(b"busybox stat -c %a private.note") == b"600",
                "the guest note is not private")
        packages = console.command(b"nit list")
        require(b"Draft updated" in console.command(b"nixith add jq tree"), "could not edit the draft")
        escapes = b"".join(f"\\{byte:03o}".encode("ascii") for byte in COMMENT[2:])
        require(not console.command(b"printf '\\n# " + escapes + b"\\n' >>" + PROFILE),
                "could not append a UTF-8 comment")
        check_draft(console)
        expected = profile_digest(console)

        before = tree(work)
        code, reply = offline(export, work, env)
        require(code != 0 and b"already in use" in reply, "export did not refuse the running VM")
        require(tree(work) == before, "export changed files while the VM was running")

    print("Exporting the saved draft without QEMU", flush=True)
    check_snapshot(source)
    original = fingerprint(source)
    before = tree(work)
    code, _ = offline(export, work, env)
    require(code == 0, "could not export the saved draft")
    after = tree(work)
    require(after.keys() == before.keys() | {destination}
            and all(after[path] == info for path, info in before.items() if path != output),
            "export changed the project beyond the requested file")
    info = destination.lstat()
    require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_uid == os.getuid() and info.st_nlink == 1, "the exported draft is not private")
    content = destination.read_bytes()
    require(hashlib.sha256(content).hexdigest().encode("ascii") == expected,
            "the exported draft bytes differ from the guest profile")
    require(COMMENT + b"\n" in content and NOTE not in content,
            "export lost the UTF-8 comment or included the private note")
    require(fingerprint(source) == original, "export changed the saved VM")

    before = tree(work)
    saved_export = fingerprint(destination)
    code, _ = offline(export, work, env)
    require(code != 0, "export accepted an existing destination")
    require(tree(work) == before and fingerprint(destination) == saved_export
            and fingerprint(source) == original, "repeated export changed a file")

    print("Reopening the VM and replacing its draft with a symbolic link", flush=True)
    with launcher(desk, work, env, password) as console:
        login(console, False)
        require(console.command(b"cat private.note") == NOTE, "the private note did not survive")
        require(profile_digest(console) == expected, "the saved draft did not survive")
        check_draft(console)
        require(console.command(b"nit list") == packages, "reopening the VM changed installed packages")
        require(not console.command(b"busybox mv " + PROFILE + b" " + PROFILE + b".saved"),
                "could not move the draft")
        require(not console.command(b"busybox ln -s profile.nith.saved " + PROFILE),
                "could not link the draft")
        require(console.command(b"busybox test -L " + PROFILE + b" && echo linked") == b"linked",
                "the guest profile is not a symbolic link")
        require(profile_digest(console) == expected, "the link does not point to the original draft")

    linked = fingerprint(source)
    before = tree(work)
    code, _ = offline([*desk, "--save-config", output.relative_to(work) / "linked.nith"], work, env)
    require(code != 0, "export accepted a symbolic link as the draft")
    require(tree(work) == before and fingerprint(source) == linked
            and fingerprint(destination) == saved_export, "rejected link export changed a file")
    print("PASS offline draft export, exact bytes, private permissions and link refusal")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path, help="path to the current nixith-installer-tty-7.4.pyz")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    qemu = Path(os.environ.get("QEMU", ""))
    if not qemu.is_absolute() or not qemu.is_file() or not os.access(qemu, os.X_OK):
        parser.error("set QEMU to an absolute, executable QEMU binary")
    debugfs = shutil.which("debugfs")
    if debugfs is None:
        parser.error("debugfs is required on PATH")
    os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix="nx-console-draft-", dir="/dev/shm") as directory:
            exercise(args.archive, Path(directory), qemu, Path(debugfs).absolute())
    except (AssertionError, OSError, sp.SubprocessError, zipfile.BadZipFile) as error:
        # Keep serial output and the generated password out of diagnostics.
        message = "".join(char for char in str(error) if char.isprintable())
        raise SystemExit(f"FAIL {message}") from None


if __name__ == "__main__":
    main()
