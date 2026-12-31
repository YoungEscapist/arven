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
# vm_access_pam puts tools first so this is the build module, not a test.
import workstation_crypto

STEPS = {
    "pending": "unaccepted request discarded",
    "started": "completed action not replayed",
    "stopped": "unacknowledged result discarded after stop",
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
    if args.paired:
        require(not (root / "fixed/alternate").exists(), "unexpected alternate service graph")
        shutil.copyfile(pam.LAB / "restart-managed", root / "fixed/restart-managed")
    else:
        for name in ("alternate", "interrupt-action", "revision-action", "update-action"):
            (root / "fixed" / name).unlink()
    for name, target in (("init", "init"), ("check", "bin/check-access"), ("final", "bin/final")):
        shutil.copyfile(pam.LAB / ("restart-" + name), root / target)
        (root / target).chmod(0o755)
    if args.sync_rename:
        (root / "fixed/sync-rename").touch(mode=0o400)
    names = ("first", "second")
    if args.luks:
        workstation_crypto.stage(root, kernshuffle=True, modules=args.kit / "modules")
        shutil.copyfile(pam.ROOT / "boot/workstation/crypto-drivers", root / "fixed/crypto-drivers")
        shutil.copyfile(pam.LAB / "restart-volume", root / "fixed/volume")
        (root / "etc/nixith/volume").touch()
        names += ("volume",)
    # Synthetic one-run credentials are confined to the RAM-only fixture.
    # No key appears on the command line or in the persistent test volume.
    for name, data in zip(names, tokens, strict=True):
        secret = root / "root" / name
        secret.write_bytes(data)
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


def inspect_disk(fd, tokens, medium):
    disk.check(fd, medium)
    sha = hashlib.sha256()
    previous = b""
    for pos in range(0, disk.SIZE, 1 << 20):
        data = os.pread(fd, 1 << 20, pos)
        require(len(data) == 1 << 20, "short anonymous disk")
        window = previous + data
        require(not any(token in window for token in tokens), "plain test password on guest disk")
        if medium is disk.ENCRYPTED:
            require(b"$argon2id$" not in window and b"nith-access-1" not in window,
                    "test credential record or policy visible on the encrypted medium")
        previous = data[-64:]
        sha.update(data)
    return sha.digest()


def report(phase, serial, tokens, medium, *, paired=False, sync_rename=False):
    require(not any(token in serial for token in tokens) and b"$argon2" not in serial,
            "credential leaked to the serial port")
    lines = serial.decode("utf-8", "replace").splitlines()
    recovered = [line for line in lines if line.startswith("NX-RECOVERED ")]
    if phase.startswith("after-") and phase.endswith("-rename"):
        require(recovered in (["NX-RECOVERED staged"], ["NX-RECOVERED published"]),
                "missing rename outcome")
        if sync_rename:
            require(recovered == ["NX-RECOVERED published"], "flushed rename not recovered")
        print("PASS", phase, recovered[0].split()[1], flush=True)
    else:
        require(not recovered, "unexpected rename outcome")
    markers = [line for line in lines if line.startswith(("NX-REBOOT ", "NX-IDENTITY-", "NIXITH-SHUTDOWN"))]
    expected = []
    if medium is disk.ENCRYPTED:
        if phase == "seed":
            expected.append("NX-REBOOT login cannot open LUKS2")
        journal = "recovery" if phase in medium.restarts else "clean"
        expected.append("NX-REBOOT LUKS2 opened, ext4 " + journal)
    expected += ["NX-REBOOT Linux 7.4.0 " + phase, "NX-REBOOT fresh runtime, unit stopped"]
    if paired:
        expected.append("NX-REBOOT supervised verifier, Rust and Rattle 544/544")
    if phase == "seed":
        expected += ["NX-REBOOT login and policy saved"]
    elif phase in medium.cuts:
        if phase in ("cut-started", "cut-stopped"):
            expected += ["NX-IDENTITY-ENTERED"]
        if sync_rename:
            require(phase.endswith("-rename"), "expected a rename interruption")
            expected.append("NX-REBOOT flushed rename, writer still waiting")
        expected += ["NX-REBOOT cut=" + phase.removeprefix("cut-")]
    else:
        expected += ["NX-REBOOT " + STEPS[phase.removeprefix("after-")],
                     "NX-REBOOT fresh authorization", "NX-IDENTITY-ENTERED",
                     "NX-REBOOT one result, service stopped"]
    if phase not in medium.cuts:
        if paired:
            expected.append("NX-REBOOT clean verifier stop, socket removed")
        expected.append("NX-REBOOT ext4 unmounted")
        if medium is disk.ENCRYPTED:
            expected.append("NX-REBOOT LUKS2 closed, ext4 clean")
        expected.append("NIXITH-SHUTDOWN")
    require(markers == expected and not any(s.startswith("ninit: ") and s.endswith(" failed") for s in lines),
            f"unexpected restart trace for {phase}: {markers[-5:]!r}")


def exercise(args):
    medium = disk.ENCRYPTED if args.luks else disk.ACCESS
    require(tuple(STEPS) == medium.checkpoints, "unexpected access test phases")
    require(sp.check_output(["stat", "-f", "-c", "%T", "/dev/shm"]).strip() == b"tmpfs",
            "access restart tests require a memory-backed temporary directory")
    with tempfile.TemporaryDirectory(prefix="access-restart-", dir="/dev/shm") as folder, ExitStack() as stack:
        work = Path(folder)
        digest = workstation_kernel.check(args.kit)["kernel"]
        tokens = tuple(secrets.token_hex(24).encode("ascii") for _ in range(3 if args.luks else 2))
        require(len(set(tokens)) == len(tokens), "duplicate test credentials")
        first, other = assemble(work, args, tokens)
        state = disk.allocate(stack, medium)

        def boot(phase, fd):
            serial = ram_lab.launch(work, args.kit / "bzImage", first if phase == "seed" else other,
                                    lab="access", tcg=args.tcg, reboot=(fd, phase, digest), encrypted=args.luks)
            report(phase, serial, tokens, medium, paired=args.paired, sync_rename=args.sync_rename)
            if args.luks:
                disk.check_luks(fd)
            else:
                disk.check_ext4(fd, medium, recovery=phase in medium.cuts)
            print("PASS", phase, flush=True)

        boot("seed", state)
        before = inspect_disk(state, tokens, medium)
        for step in args.step or STEPS:
            with ExitStack() as clone:
                target = disk.duplicate(clone, state, medium)
                boot("cut-" + step, target)
                inspect_disk(target, tokens, medium)
                boot("after-" + step, target)
                inspect_disk(target, tokens, medium)
                print("PASS", STEPS[step], flush=True)
        require(before == inspect_disk(state, tokens, medium), "initial guest disk was modified")
        volume = "LUKS2 with ext4" if args.luks else "ext4"
        if args.paired:
            print(f"PASS {1 + 2 * len(args.step or STEPS)} supervised verifier starts, "
                  "544 Rust/Rattle checks each, no reused authorization")
        print(f"PASS initial disk unchanged, no plaintext test passwords on {volume} or serial output")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--kit", required=True, type=Path)
    p.add_argument("--ninit", required=True, type=Path)
    p.add_argument("--nith", type=Path, default=pam.ROOT / "build/nith-host")
    p.add_argument("--engine", type=Path, default=pam.access_policy.ORACLE)
    p.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    p.add_argument("--mkfs", type=Path, default=Path(shutil.which("mkfs.ext4") or "/sbin/mkfs.ext4"))
    p.add_argument("--tcg", action="store_true")
    p.add_argument("--paired", action="store_true", help="supervise the Rust/Rattle verifier with ninit")
    p.add_argument("--luks", action="store_true", help="use a disposable LUKS2 container for the account and rule")
    p.add_argument("--sync-rename", action="store_true", help="flush only the three paused rename checkpoints")
    p.add_argument("--step", action="append", choices=STEPS, help="select one or more isolated interruptions")
    p.set_defaults(console=True, local=True, doas=True, doas_action=True, sudo_validate=False,
                   sudo_session=False, policy=pam.ACTION_POLICY)
    args = p.parse_args()
    if args.sync_rename:
        args.step = args.step or [step for step in STEPS if step.endswith("-rename")]
        if not all(step.endswith("-rename") for step in args.step):
            p.error("--sync-rename only supports rename checkpoints")
    if args.paired:
        args.doas_service = True
        args.policy = pam.SERVICE_POLICY
    if not os.getuid() or not os.geteuid() or not args.busybox:
        p.error("run as an ordinary build account with the static BusyBox path")
    os.umask(0o022)
    try:
        exercise(args)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"access reboot: {error}")
