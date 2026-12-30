#!/usr/bin/env python3
"""Cold boot a mixed package and ninit profile using a disposable memfd as its only drive."""
import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

import vm_source_profile as profile
from source_case import HOST, LAB, ROOT, require
import console_drivers
import console_install
import diagnostic_input
import image
import mixed_disk
import ram_lab
import workstation_kernel

EVENTS = {
    "seed": "mixed active and note saved",
    "resume": "interrupted after selecting binary-only",
    "recover": "pending change restored then binary-only committed",
    "damage": "damaged inactive object rejected before session",
    "rollback": "clean medium restored mixed generation and note",
    "after-packages": "restored mixed selection before commit",
    "after-graph": "restored mixed selection before commit",
    "after-services": "retained committed selection and rolled back",
    "after-commit": "retained committed selection and rolled back",
    **{"cut-" + step: "cut=" + step for step in mixed_disk.CHECKPOINTS},
    **{"after-" + step: "saved source project complete after recovery" for step in mixed_disk.SOURCE_PUBLICATION},
}


COMPONENT_EVENTS = {
    **EVENTS,
    "seed": "header disabled and note saved",
    "after-packages": "restored header off before commit",
    "after-graph": "restored header off before commit",
    "after-services": "retained header on and rolled back",
    "after-commit": "retained header on and rolled back",
}


VARIANT_EVENTS = {
    **EVENTS,
    "seed": "hex selected and note saved",
    "after-packages": "restored hex and its dependencies before commit",
    "after-graph": "restored hex and its dependencies before commit",
    "after-services": "retained C array and rolled back to hex",
    "after-commit": "retained C array and rolled back to hex",
}


def disk_digest(fd):
    mixed_disk.check(fd)
    sha = hashlib.sha256()
    for offset in range(0, mixed_disk.SIZE, 1 << 20):
        data = os.pread(fd, 1 << 20, offset)
        require(len(data) == 1 << 20, "short anonymous disk")
        sha.update(data)
    return sha.digest()


def assemble(work, args):
    if args.outputs:
        import vm_source_variants as variants
        root = variants.stage(work, args, variants.Pair.expected(work, HOST.system))
    elif args.activate:
        import vm_source_components as components
        root = components.stage(work, args, components.Header.expected(work, HOST.system))
    else:
        root = profile.stage_tree(work, args)
    selected = {name: deps for name, deps in console_drivers.STORAGE.items()
                if name.startswith(("drivers/virtio/", "drivers/block/", "fs/jbd2/", "fs/ext4/",
                                    "fs/mbcache", "lib/crc/"))}
    diagnostic_input.stage_modules(root, args.kit / "modules", "storage", selected, 4 << 20)
    (root / "state").mkdir(mode=0o700)
    (root / "bin/machine").rename(root / "bin/before-drivers")
    for name, target in (("init", "init"), ("device", "bin/machine"), ("final", "bin/final"),
                         ("check", "bin/profile-check")):
        shutil.copyfile(LAB / ("reboot-" + name), root / target)
        (root / target).chmod(0o755)
    index = (root / "etc/nit/index.tsv").read_text().splitlines()
    probe = "xxd-render-c" if args.outputs else ("xxd-header" if args.activate else "xxd-include")
    outputs = [row.split("\t") for row in index[1:] if row.split("\t")[:3] == [HOST.system, probe, "0.1"]]
    require(len(outputs) == 1, "unexpected package list")
    output = outputs[0]
    (root / "etc/nixith/source-out").write_text(output[3] + "\n")
    console_install.bundle(root, args.mkfs.resolve(strict=True), "bin/mkfs.ext4", "ext-tools")
    shutil.copyfile(ROOT / "boot/console-install/mke2fs.conf", root / "etc/mke2fs.conf")
    require(not any(p.lstat().st_mode & 0o6000 for p in root.rglob("*")), "unexpected set-ID file")
    first = work / "seed.cpio"
    image.cpio(root, first)
    # The next boots cannot reinstall: drop all payloads and filesystem creation tools.
    shutil.rmtree(root / "input/cache/nar")
    for item in (root / "input").glob("*.nar"):
        item.unlink()
    (root / "bin/mkfs.ext4").unlink()
    (root / "etc/mke2fs.conf").unlink()
    shutil.rmtree(root / "lib/ext-tools")
    require({p.name for p in (root / "input").iterdir()} == {"cache"} and
            {p.name for p in (root / "input/cache").iterdir()} == {"metadata"},
            "unexpected reboot input")
    after = work / "reboot.cpio"
    image.cpio(root, after)
    return first, after


def report(phase, serial, events=EVENTS):
    lines = serial.decode("ascii", "replace").splitlines()
    markers = [line.removeprefix("NIT-REBOOT ") for line in lines if line.startswith("NIT-REBOOT ")]
    expected = ["Linux 7.4.0 phase=" + phase]
    if phase != "damage":
        expected.extend(("signed store verified", "journal resolved before user services"))
    clean = phase not in mixed_disk.CUTS
    expected.append(events[phase])
    if clean:
        expected.append("ext4 unmounted")
    ok = (("NIXITH-SHUTDOWN" in lines) == clean and markers == expected and
          ("NIT-PROFILE verified guest store mounted read-only" in lines) == (phase != "damage"))
    result = [line.removeprefix("NIT-PROJECT state=") for line in lines if line.startswith("NIT-PROJECT ")]
    if phase.startswith("after-source-"):
        ok &= result in (["published"], ["absent"])
        if phase != "after-source-renamed":
            ok &= result == (["absent"] if phase == "after-source-staged" else ["published"])
    else:
        ok &= not result
    if phase == "damage":
        ok &= "ninit: seed-image failed" in lines
    else:
        ok &= not any(row.startswith("ninit: ") and row.endswith(" failed") for row in lines)
    if not ok or any("panicked at " in row for row in lines):
        for line in lines[-32:]:
            print("".join(c for c in line if c.isprintable())[:180], file=sys.stderr)
        raise ValueError(f"{phase}: incomplete reboot checks")
    if result:
        print("PASS", phase, "name", result[0], flush=True)
    print("PASS", phase, events[phase],
          "and clean ext4 unmount" if clean else "and dirty ext4 at abrupt VM stop", flush=True)


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="nit-reboot-") as directory, ExitStack() as stack:
        work = Path(directory)
        meta = workstation_kernel.check(args.kit)
        first, after = assemble(work, args)
        state = mixed_disk.allocate(stack)

        def boot(phase, target):
            result = ram_lab.launch(work, args.kit / "bzImage", first if phase == "seed" else after,
                                    lab="source", tcg=args.tcg, reboot=(target, phase, meta["kernel"]))
            mixed_disk.check_ext4(target, recovery=phase in mixed_disk.CUTS)
            events = VARIANT_EVENTS if args.outputs else (COMPONENT_EVENTS if args.activate else EVENTS)
            report(phase, result, events)

        boot("seed", state)
        if args.power_cut:
            before = disk_digest(state)
            for step in args.step or mixed_disk.CHECKPOINTS:
                if step in mixed_disk.SOURCE_PUBLICATION and not (args.activate or args.outputs):
                    continue
                cut, restart = "cut-" + step, "after-" + step
                with ExitStack() as clone:
                    target = mixed_disk.duplicate(clone, state)
                    require(before == disk_digest(target), "incorrect medium copy")
                    boot(cut, target)
                    boot(restart, target)
            if (args.activate or args.outputs) and not args.step:
                with ExitStack() as clone:
                    target = mixed_disk.duplicate(clone, state)
                    require(before == disk_digest(target), "incorrect medium copy")
                    boot("damage", target)
                    require(before != disk_digest(target), "inactive output damage did not reach the copy")
            require(before == disk_digest(state), "seed medium changed during interrupted operations")
            return

        for phase in mixed_disk.PHASES[1:]:
            if phase == "damage":
                before = disk_digest(state)
                target = mixed_disk.duplicate(stack, state)
                require(before == disk_digest(target), "incorrect medium copy")
            else:
                target = state
            boot(phase, target)
            if phase == "damage":
                require(before != disk_digest(target) and before == disk_digest(state),
                        "damage was not isolated to the copy")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--session", required=True, type=Path)
    parser.add_argument("--nit", required=True, type=Path)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--mkfs", type=Path, default=Path(shutil.which("mkfs.ext4") or "/sbin/mkfs.ext4"))
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--power-cut", action="store_true", help="abruptly stop and restart disposable QEMU children")
    parser.set_defaults(system=HOST.system, mixed=True, image_only=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--activate", type=Path, help="exercise the signed optional header during power cuts")
    mode.add_argument("--outputs", type=Path, help="exercise the two signed xxd-render variants during power cuts")
    parser.add_argument("--engine", type=Path, help="Rattle selection checker for --outputs")
    parser.add_argument("--step", action="append", choices=mixed_disk.CHECKPOINTS,
                        help="run selected interruption cases only")
    options = parser.parse_args()
    if options.step and (not options.power_cut or (not (options.activate or options.outputs) and
            any(step in mixed_disk.SOURCE_PUBLICATION for step in options.step))):
        parser.error("--step requires --power-cut and an appropriate source profile")
    if (options.activate or options.outputs) and not options.power_cut:
        parser.error("--activate and --outputs require --power-cut")
    if bool(options.outputs) != bool(options.engine):
        parser.error("--outputs and --engine must be supplied together")
    if not os.getuid() or not os.geteuid():
        parser.error("run the reboot test as an ordinary user")
    os.umask(0o022)
    try:
        exercise(options)
    except (OSError, ValueError, sp.SubprocessError) as exc:
        sys.exit(f"mixed reboot: {exc}")
