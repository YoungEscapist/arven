#!/usr/bin/env python3
"""Regenerate the transferred Source Kit inventories offline in a Linux 7.4.0 RAM guest."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

from source_case import ARM, ARM_PIN, LAB, ROOT, require
import build_inputs
import image
import ram_lab
import source_kit as kit


def install_inputs(work, root, paths):
    platform = None
    expected = []
    for index, source in enumerate(paths):
        folder = work / f"incoming-{index}"
        kit.receive(source, folder)
        choice, request, _ = kit.checked(folder, None)
        if platform is None:
            platform = choice.system
        require(choice.system == platform, "use a single architecture per guest")
        destination = root / "kits" / str(index)
        folder.rename(destination)
        expected.append(f"NX-KIT {index} {kit.field(kit.raw(destination / 'inputs.tsv'))}")
        selection = kit.plan(destination, choice, request, "--print-lock",
                             "--require-build-lock", destination / "build.lock")
        (destination / "selection.lock").write_bytes(selection)
        (destination / "expected").write_text(expected[-1] + "\n", encoding="ascii")
        for path in [*destination.rglob("*"), destination]:
            path.chmod(0o555 if path.is_dir() else 0o444)
    return platform, expected


def stage(work, args):
    root = work / "root"
    for folder in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "kits", "work"):
        (root / folder).mkdir(parents=True)
    platform, expected = install_inputs(work, root, args.kits)
    (root / "etc/nixith/platform").write_text(platform + "\n")
    require(args.system in (None, platform), "kit platform differs from the requested guest")
    arm = platform == ARM.system
    if arm:
        tree = build_inputs.unpack("arm-busybox", ARM_PIN, args.cache_nit, args.arm_inputs, False, work)
        busybox = build_inputs.component(tree, "bin/busybox")
        programs = {"nit": args.arm_nit, "ninit": args.arm_programs / "ninit", "nith": args.arm_nith}
        ram_lab.arm_programs(root, programs, args.arm_tools)
    else:
        busybox = args.busybox
        ram_lab.native_programs(root, {"ninit": args.ninit, "nith": kit.NITH, "nit": kit.NIT})
    require(busybox and image.sha(busybox) == ram_lab.BUSYBOX[platform],
            "expected pinned static BusyBox for this platform")
    for source, dest in ((busybox, "bin/busybox"), (LAB / "kit-init", "init"),
                         (LAB / "machine", "bin/machine"), (LAB / "check-kit", "bin/check-kit"),
                         (ROOT / "boot/final", "bin/final")):
        shutil.copyfile(source, root / dest)
        (root / dest).chmod(0o755)
    (root / "bin/sh").symlink_to("busybox")
    (root / "bin/ninitctl").symlink_to("ninit")
    services = root / "etc/nixith/services"
    image.run(kit.NITH, "compile", LAB / "kit.nith", services)
    image.run(args.ninit, "--check", services)
    require(not any(item.lstat().st_mode & 0o6000 for item in root.rglob("*")), "unexpected set-ID file")
    initrd = work / "kit.cpio"
    image.cpio(root, initrd)
    return platform, expected, initrd


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="kit-guest-") as tmp:
        work = Path(tmp)
        platform, expected, initrd = stage(work, args)
        arm = platform == ARM.system
        kernel = args.kernel or (args.arm_tools / "kernel/Image" if arm else image.kernel)
        output = ram_lab.launch(work, kernel, initrd, lab="source", arm=arm, tcg=args.tcg)
        lines = output.decode("utf-8", "replace").splitlines()
        markers = [line for line in lines if line.startswith("NX-KIT ")]
        if (markers != expected + ["NX-KIT complete"] or "NIXITH-SHUTDOWN" not in lines or any(
                line.startswith("ninit: ") and line.endswith(" failed") for line in lines)):
            for line in lines[-22:]:
                print("".join(c for c in line if c.isprintable())[:180], file=sys.stderr)
            raise ValueError(f"{platform} kit inventory or shutdown mismatch")
        print(f"PASS {platform} Linux 7.4.0 ninit UID 1000, {len(expected)} imported kits")
        print("PASS read-only inputs, source selection, build lock, inventory and refusals for changed lock and contents")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("kits", type=Path, nargs="+")
    parser.add_argument("--system", choices=kit.TARGETS)
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--arm-nit", type=Path, default=ROOT / "build/arm-kit/nit")
    parser.add_argument("--arm-nith", type=Path, default=ROOT / "build/arm-kit-compiler/nith")
    parser.add_argument("--arm-programs", type=Path, default=ROOT / "build/arm-source-nit")
    parser.add_argument("--arm-inputs", type=Path, default=ROOT / "build/arm-inputs")
    parser.add_argument("--arm-tools", type=Path, default=ROOT / "build/arm-toolchain")
    parser.add_argument("--cache-nit", type=Path, default=image.nit / "target/native-cache/release/nit")
    parser.add_argument("--kernel", type=Path)
    parser.add_argument("--tcg", action="store_true")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid() or len(options.kits) > 8:
        parser.error("run as a normal user with up to eight kits of one architecture")
    os.umask(0o022)
    try:
        exercise(options)
    except (OSError, ValueError, sp.SubprocessError) as exc:
        sys.exit(f"kit guest: {exc}")
