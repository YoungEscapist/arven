#!/usr/bin/env python3
"""Interrupt the fixed PAM diagnostic and its writers on a volatile ext4 guest."""
import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import subprocess as sp
import sys
import tempfile

import vm_access_pam as pam
import console_drivers
import console_install
import diagnostic_input
import image
import mixed_disk as disk
import ram_lab
import workstation_kernel

MEDIUM = disk.ACCESS
STEPS = {
    "pending": "unaccepted request discarded",
    "started": "completed action not replayed",
    "revoke": "staged revoke kept requests closed until explicit retry",
    "revoke-rename": "interrupted revoke rename recovered a complete table",
    "revoked": "committed denial survived reboot",
    "restore": "staged restoration did not enable the action on reboot",
    "restore-rename": "interrupted restoration recovered a complete table",
    "restored": "committed permission survived, no cached authentication",
    "password": "old login retained until staged password confirmed",
    "password-rename": "interrupted password rename recovered one complete record",
    "changed": "committed password accepted, old password denied",
}


def require(condition, why):
    if not condition:
        raise ValueError(why)


def assemble(work, args, tokens):
    root = pam.prepare_tree(work, args)
    selected = {name: deps for name, deps in console_drivers.STORAGE.items()
                if name.startswith(("drivers/virtio/", "drivers/block/", "fs/jbd2/", "fs/ext4/",
                                    "fs/mbcache", "lib/crc/"))}
    diagnostic_input.stage_modules(root, args.kit / "modules", "storage", selected, 4 << 20)
    # The disk only contains state. Never run a script or load a service
    # definition from the writable medium.
    (root / "etc/nixith").rename(root / "fixed")
    (root / "etc/nixith").mkdir()
    (root / "state").mkdir(mode=0o700)
    for name in ("alternate", "interrupt-action", "revision-action", "update-action"):
        (root / "fixed" / name).unlink()
    for name, target in (("init", "init"), ("check", "bin/check-access"), ("final", "bin/final")):
        shutil.copyfile(pam.LAB / ("restart-" + name), root / target)
        (root / target).chmod(0o755)
    # Synthetic one-run credentials are confined to the RAM-only fixture.
    # No key appears on the command line or in the persistent test volume.
    for name, data in zip(("first", "second"), tokens, strict=True):
        secret = root / "root" / name
        secret.write_bytes(data + b"\n")
        secret.chmod(0o600)
    console_install.bundle(root, args.mkfs.resolve(strict=True), "bin/mkfs.ext4", "ext-tools")
    shutil.copyfile(pam.ROOT / "boot/console-install/mke2fs.conf", root / "etc/mke2fs.conf")
    require(not any(p.lstat().st_mode & 0o6000 for p in root.rglob("*")), "unexpected set-ID file")
    first = work / "seed.cpio"
    image.cpio(root, first)
    (root / "bin/mkfs.ext4").unlink()
    (root / "etc/mke2fs.conf").unlink()
    shutil.rmtree(root / "lib/ext-tools")
    other = work / "after.cpio"
    image.cpio(root, other)
    return first, other


def inspect_disk(fd, tokens):
    disk.check(fd, MEDIUM)
    sha = hashlib.sha256()
    previous = b""
    for pos in range(0, disk.SIZE, 1 << 20):
        data = os.pread(fd, 1 << 20, pos)
        require(len(data) == 1 << 20, "short anonymous disk")
        window = previous + data
        require(not any(token in window for token in tokens), "plain test password on guest disk")
        previous = data[-64:]
        sha.update(data)
    return sha.digest()


def report(phase, serial, tokens):
    require(not any(token in serial for token in tokens) and b"$argon2" not in serial,
            "credential leaked to the serial port")
    lines = serial.decode("utf-8", "replace").splitlines()
    recovered = [line for line in lines if line.startswith("NX-RECOVERED ")]
    if phase.startswith("after-") and phase.endswith("-rename"):
        require(recovered in (["NX-RECOVERED staged"], ["NX-RECOVERED published"]),
                "missing rename outcome")
        print("PASS", phase, recovered[0].split()[1], flush=True)
    else:
        require(not recovered, "unexpected rename outcome")
    markers = [line for line in lines if line.startswith(("NX-REBOOT ", "NX-IDENTITY-", "NIXITH-SHUTDOWN"))]
    expected = ["NX-REBOOT Linux 7.4.0 " + phase, "NX-REBOOT fresh runtime, unit stopped"]
    if phase == "seed":
        expected += ["NX-REBOOT login and policy saved"]
    elif phase in MEDIUM.cuts:
        if phase == "cut-started":
            expected += ["NX-IDENTITY-ENTERED"]
        expected += ["NX-REBOOT cut=" + phase.removeprefix("cut-")]
    else:
        expected += ["NX-REBOOT " + STEPS[phase.removeprefix("after-")],
                     "NX-REBOOT fresh authorization", "NX-IDENTITY-ENTERED",
                     "NX-REBOOT one result, service stopped"]
    if phase not in MEDIUM.cuts:
        expected += ["NX-REBOOT ext4 unmounted", "NIXITH-SHUTDOWN"]
    require(markers == expected and not any(s.startswith("ninit: ") and s.endswith(" failed") for s in lines),
            f"unexpected restart trace for {phase}: {markers[-5:]!r}")


def exercise(args):
    require(tuple(STEPS) == MEDIUM.checkpoints, "unexpected access test phases")
    require(sp.check_output(["stat", "-f", "-c", "%T", "/dev/shm"]).strip() == b"tmpfs",
            "access restart tests require a memory-backed temporary directory")
    with tempfile.TemporaryDirectory(prefix="access-restart-", dir="/dev/shm") as folder, ExitStack() as stack:
        work = Path(folder)
        digest = workstation_kernel.check(args.kit)["kernel"]
        tokens = (secrets.token_hex(24).encode("ascii"), secrets.token_hex(24).encode("ascii"))
        first, other = assemble(work, args, tokens)
        state = disk.allocate(stack, MEDIUM)

        def boot(phase, fd):
            serial = ram_lab.launch(work, args.kit / "bzImage", first if phase == "seed" else other,
                                    lab="access", tcg=args.tcg, reboot=(fd, phase, digest))
            report(phase, serial, tokens)
            disk.check_ext4(fd, MEDIUM, recovery=phase in MEDIUM.cuts)
            print("PASS", phase, flush=True)

        boot("seed", state)
        before = inspect_disk(state, tokens)
        for step in args.step or STEPS:
            with ExitStack() as clone:
                target = disk.duplicate(clone, state, MEDIUM)
                boot("cut-" + step, target)
                inspect_disk(target, tokens)
                boot("after-" + step, target)
                inspect_disk(target, tokens)
                print("PASS", STEPS[step], flush=True)
        require(before == inspect_disk(state, tokens), "initial guest disk was modified")
        print("PASS initial disk unchanged, no plaintext test passwords on ext4 or serial output")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--kit", required=True, type=Path)
    p.add_argument("--ninit", required=True, type=Path)
    p.add_argument("--nith", type=Path, default=pam.ROOT / "build/nith-host")
    p.add_argument("--engine", type=Path, default=pam.access_policy.ORACLE)
    p.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    p.add_argument("--mkfs", type=Path, default=Path(shutil.which("mkfs.ext4") or "/sbin/mkfs.ext4"))
    p.add_argument("--tcg", action="store_true")
    p.add_argument("--step", action="append", choices=STEPS, help="select one or more isolated interruptions")
    p.set_defaults(console=True, local=True, doas=True, doas_action=True, sudo_validate=False,
                   sudo_session=False, policy=pam.ACTION_POLICY)
    args = p.parse_args()
    if not os.getuid() or not os.geteuid() or not args.busybox:
        p.error("run as an ordinary build account with the static BusyBox path")
    os.umask(0o022)
    try:
        exercise(args)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"access reboot: {error}")
