#!/usr/bin/env python3
"""Exercise a signed source NAR and its ninit service through the existing nixith transaction."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

import vm_source_build as build
from source_case import LAB, NAME, ROOT, digest, require
import image
import local_index
import personal

PHASES = [
    "Linux 7.4.0",
    "damaged dependency rejected before publication",
    "signed runtime verified, private empty selection",
    "verified guest store mounted read-only",
    "package and convert service active, worker retained",
    "rollback restored empty selection and service graph",
    "recovered before and during graph activation",
    "recovered after commit and at both rollback boundaries",
    "failed service restored both selections, same worker PID",
    "complete",
]


MIXED_PHASES = PHASES[:4] + [
    "cached hello and built xxd active with both services",
    "binary-only kept hello and stopped convert",
    "rollback restored mixed package and service generations",
    "interrupted removal recovered both packages and retained worker",
    "source-only kept xxd and stopped greet",
    "failed cached action restored the source-only selection",
    "complete",
]


def inputs(work, args):
    case, _ = build.prepare_target(work, args, mixed=args.mixed)
    with personal.directory(args.package.parent) as parent:
        result = personal.read(parent, args.package.name, case.target.size)
    build.verify(work, args.nit, case, result, 0)
    root = work / "root"
    for folder in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "tmp", "home/demo", "nix", "input"):
        (root / folder).mkdir(parents=True)
    (root / "input" / (digest(result) + ".nar")).write_bytes(result)
    (root / "input" / (digest(case.nar) + ".nar")).write_bytes(case.nar)
    meta = root / "etc/nit"
    shutil.copytree(work / "meta", meta)
    names = [NAME]
    if args.mixed:
        import source_mixed
        source_mixed.stage(work, args.nit, case, meta, root / "input")
        names.append(case.target.binary[0])
    lock = local_index.lock_for(args.nit, {p.name: p for p in meta.iterdir()}, names, target=case.target.system)
    (meta / "available.lock").write_bytes(lock)
    (meta / "managed").write_bytes(b"source-profile\n")
    return root, case


def stage_tree(work, args):
    root, case = inputs(work, args)
    meta = root / "etc/nit"
    if args.mixed:
        for name in ("mixed.nith", "binary.nith", "mixed-check"):
            shutil.copyfile(LAB / name, meta / name)
    for name in ("profile.nith", "base.nith"):
        shutil.copyfile(LAB / name, meta / name)
    for name in ("passwd", "group"):
        shutil.copyfile(ROOT / "configs/console/etc" / name, root / "etc" / name)
    for source, target in (
            (case.tree / "bin/busybox", "bin/busybox"), (ROOT / "boot/final", "bin/final"),
            (ROOT / "boot/user-profile/svc", "bin/svc"), (LAB / "profile-init", "init"),
            (LAB / "seed-image", "bin/seed-image"), (LAB / "bind-image", "bin/bind-image"),
            (LAB / "profile-check", "bin/profile-check")):
        shutil.copyfile(source, root / target)
        (root / target).chmod(0o755)
    for alias in ("sh", "id", "cat", "false", "true"):
        (root / "bin" / alias).symlink_to("busybox")
    (root / "bin/ninitctl").symlink_to("ninit")
    build.guest_tools(root, case, args, session=args.session)
    services = root / "etc/nixith/services"
    boot = LAB / "profile-boot.nith"
    if args.image_only or args.mixed:
        template = boot.read_text()
        if args.image_only:
            template = template.replace("wants = [profile-check]", "wants = [bind-image]")
        if args.mixed:
            # The signed glibc closure needs room for both the verified stream and its tree.
            template = template.replace("memory_max = 64MiB", "memory_max = 192MiB")
        boot = work / "image-boot.nith"
        boot.write_text(template)
    image.run(args.nith, "compile", boot, services)
    image.run(args.ninit, "--check", services)
    require(not any(p.lstat().st_mode & 0o6000 for p in root.rglob("*")), "unexpected set-ID file")
    return root


def stage(work, args):
    root = stage_tree(work, args)
    output = work / "test.cpio"
    image.cpio(root, output)
    return output


def report(serial, phases):
    lines = serial.decode("ascii", "replace").splitlines()
    markers = [line.removeprefix("NIT-PROFILE ") for line in lines if line.startswith("NIT-PROFILE ")]
    if markers != phases or "NIXITH-SHUTDOWN" not in lines or any(
            "panicked at " in row or (row.startswith("ninit: ") and row.endswith(" failed")) for row in lines):
        for line in lines[-28:]:
            print("".join(c for c in line if c.isprintable())[:180], file=sys.stderr)
        raise ValueError("the guest did not finish its source profile tests")
    for line in markers:
        print("PASS", line)


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="nit-switch-") as directory:
        work = Path(directory)
        initrd = stage(work, args)
        phases = MIXED_PHASES if args.mixed else PHASES
        if args.image_only:
            phases = phases[:4]
        report(build.launch(work, args, initrd), phases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--nit", type=Path, required=True)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    build.target_options(parser)
    parser.add_argument("--mixed", action="store_true", help="add signed cache package hello")
    parser.add_argument("--image-only", action="store_true")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run this lab as an ordinary user")
    os.umask(0o022)
    try:
        exercise(options)
    except (OSError, ValueError, sp.SubprocessError) as exc:
        sys.exit(f"nit source profile: {exc}")
