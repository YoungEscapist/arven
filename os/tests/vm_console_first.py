#!/usr/bin/env python3
"""Exercise explicit first-login review, refusal, service failure and rollback in private VMs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess as sp
import sys
import tempfile
import zipfile

from vm_console_tty import (BOOT_TIMEOUT, PROMPT, ROOT, audit_qemu, check_snapshot, clean,
                            install, launcher, login, require, verify_archive)
from vm_console_transfer import account_option, command, environment, reboot, ARCHIVE, SNAPSHOT


REVIEW = b"Type view, apply or Enter to keep a draft > "
BASE = b"Package generation 1  Service generation 1"
ACTIVE = b"Package generation 2  Service generation 2"


def compile_profile(folder, body, base):
    source = folder / "first.nith"
    source.write_bytes(body)
    image = folder / "image"
    archive = folder / ARCHIVE
    sp.run([sys.executable, ROOT / "tools/console_install.py", image, "--serial", "--profile", base,
            "--first-profile", source], check=True, timeout=240)
    sp.run([sys.executable, ROOT / "tools/make_console_portable.py", archive, "--serial", "--media", image],
           check=True, timeout=120)
    return archive


def boot_ready(work, password, env):
    # The first snapshot is complete before the password prompt. Save a
    # pristine copy for independent choices without reinstalling each time.
    with launcher(command(work), work, env, password, interrupt=True) as c:
        install(c, False)
        c.wait(b"Password: ", "first installed boot", BOOT_TIMEOUT)
        audit_qemu(c, medium=False, tcg=False)
    disk = work / SNAPSHOT
    check_snapshot(disk)
    copy = work / "fresh.nx"
    shutil.copyfile(disk, copy)
    copy.chmod(0o600)
    return copy


def check_draft(c, body):
    expected = hashlib.sha256(body).hexdigest().encode()
    require(c.command(b"busybox sha256sum profile.nith").split()[0] == expected, "draft bytes changed")
    require(c.command(b"busybox stat -c '%u %a' profile.nith") == b"1000 600", "draft owner or mode")
    require(c.command(b"test ! -w /etc/nixith/first-profile.nith && echo immutable") == b"immutable",
            "template writable")
    require(c.command(b"id -u") == b"1000", "not the unprivileged user")


def review(c, body, choice):
    c.wait(b"Password: ", "first installed boot", BOOT_TIMEOUT)
    audit_qemu(c, medium=False, tcg=False)
    c.line(c.password)
    before = c.wait(REVIEW, "personal plan")
    require(b"First login" in before and b"+ jq" in before and b"start report" in before,
            "incomplete first plan")
    c.line(b"view")
    text = c.wait(REVIEW, "profile source")
    require(body.replace(b"\r", b"").strip() in text, "missing or altered source")
    c.line(b"apply" if choice in ("apply", "failed") else b"")
    reply = c.wait(PROMPT, "user shell after profile review", timeout=90)
    check_draft(c, body)
    if choice == "apply":
        require(b"Personal profile active." in reply and ACTIVE in reply, "activation failed")
    elif choice == "failed":
        require(b"Review stopped." in reply and b"Personal profile active." not in reply, "failed service accepted")
    else:
        require(b"Draft kept." in reply, "draft was not kept")


def selected(c, value):
    require(ACTIVE in c.command(b"nixith status"), "initial selection missing")
    require(c.command(b"cat report.log") == value, "wrong service activation count")
    require(b"generation 2 verified" in c.command(b"nit verify"), "invalid initial packages")


def inactive(c):
    require(BASE in c.command(b"nixith status"), "default profile missing")
    require(c.command(b"command -v jq || echo absent") == b"absent", "jq was selected")
    require(c.command(b"nixith recover") == b"no pending change", "pending change")
    require(c.command(b"test ! -s report.log && echo quiet") == b"quiet", "report ran")


def scenario(work, body, password, env, choice, result):
    with launcher(command(work), work, env, password) as c:
        if choice == "safe":
            account_option(c, b"safe")
            c.line(password)
            reply = c.wait(PROMPT, "safe login")
            require(b"Temporary profile." in reply and REVIEW not in reply, "safe session got an activation")
            check_draft(c, body)
        else:
            review(c, body, choice)
        if choice == "apply":
            selected(c, result)
            reboot(c)
            login(c, False)
            selected(c, result + b"\n" + result)
            require(BASE in c.command(b"nixith rollback"), "profile could not roll back")
        else:
            inactive(c)
        require(not c.command(b"echo retained >note"), "failed to save a note")
        require(not c.command(b"echo '# user edit' >>profile.nith"), "draft is not editable")
    with launcher(command(work), work, env, password) as c:
        login(c, False)
        require(REVIEW not in clean(c.output), "repeated review after a cold start")
        require(c.command(b"cat note") == b"retained", "personal file lost")
        require(c.command(b"tail -n1 profile.nith") == b"# user edit", "user draft overwritten")
        if choice == "apply":
            require(BASE in c.command(b"nixith status"), "rolled-back profile was reactivated")
            require(c.command(b"cat report.log") == result + b"\n" + result, "rolled-back report ran again")
        else:
            inactive(c)
        if choice == "skip":
            require(ACTIVE in c.command(b"nixith apply"), "deferred activation failed")
            selected(c, result)
    print(f"PASS first profile {choice}, saved draft and no automatic reactivation", flush=True)


def exercise(archive, body, result, choices, qemu):
    verify_archive(archive)
    with zipfile.ZipFile(archive) as source:
        metadata = json.loads(source.read("manifest.json")).get("first_profile")
        require(metadata == dict(sha256=hashlib.sha256(body).hexdigest(), bytes=len(body), activation="review"),
                "manifest does not identify the reviewed profile")
    with tempfile.TemporaryDirectory(prefix="nx-first-", dir="/dev/shm") as folder:
        work = Path(folder)
        shutil.copyfile(archive, work / ARCHIVE)
        verify_archive(work / ARCHIVE)
        env = environment(work, work / "home", qemu)
        password = secrets.token_hex(16).encode()
        fresh = boot_ready(work, password, env)
        for choice in choices:
            deployed = work / SNAPSHOT
            check_snapshot(deployed)
            shutil.copyfile(fresh, deployed)
            scenario(work, body, password, env, choice, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--base", type=Path, default=ROOT / "build/nixith-terminal-7.4.pyz")
    parser.add_argument("--archive", type=Path, help="already built installer with configs/user/report.nith")
    parser.add_argument("--failed-only", action="store_true", help="build only the failing service case")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid() or (args.archive and args.failed_only):
        parser.error("run as a normal user, select at most one test mode")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    if not qemu:
        parser.error("set QEMU to qemu-system-x86_64")
    qemu = Path(qemu).absolute()
    body = (ROOT / "configs/user/report.nith").read_bytes()
    choices = ("apply", "skip", "safe")
    if args.archive:
        return exercise(args.archive, body, b"42", choices, qemu)
    # The media publisher only accepts ordinary directories outside /dev.
    parent = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    if not os.access(parent, os.W_OK):
        parent = "/tmp"
    for failed in ([True] if args.failed_only else [False, True]):
        with tempfile.TemporaryDirectory(prefix="profile-media-", dir=parent) as tmp:
            draft = "# Мой профиль\n".encode() + body.replace(b"6 * 7", b"100 - 37")
            if failed:
                draft = draft.replace(b"pkg:jq/jq", b"/bin/false")
            archive = compile_profile(Path(tmp), draft, args.base.absolute())
            exercise(archive, draft, b"63", ("failed",) if failed else choices, qemu)


if __name__ == "__main__":
    main()
