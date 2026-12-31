#!/usr/bin/env python3
"""Package the fixed Linux 7.4.0 source examples for a host with only Python and QEMU."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

import arm64_runtime as arm
import image
import personal
import source_builder as portable
import source_kit as kit
import source_kit_build as build
from source_build_common import require
from make_demo import write

import ram_lab
from source_case import FILES, LAB, ROOT, digest

BOOT = ROOT / "boot/source-builder"


def executable(source, dest):
    shutil.copyfile(source, dest)
    dest.chmod(0o755)


def guest_tree(work, system, source, choice, request, args):
    root = work / "base"
    for folder in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "work", "check", "prepared",
                   "kit/meta", "kit/inputs", "intermediate", "nix/store"):
        (root / folder).mkdir(parents=True)
    (root / "etc/nixith/platform").write_text(system + "\n")
    guest = build.guest_args(choice, True)
    if system == arm.TARGET:
        arm.kernel_check(guest.kernel)
        programs = {"nit": args.arm_nit, "nith": args.arm_nith, "ninit": guest.arm_programs / "ninit"}
        ram_lab.arm_programs(root, programs, guest.arm_tools)
    else:
        require(image.kernel_version(guest.kernel) == "7.4.0", "expected Linux 7.4.0")
        ram_lab.native_programs(root, {"nit": kit.NIT, "nith": kit.NITH, "ninit": guest.ninit})
    for name in ("nit", "nith", "ninit"):
        (root / "bin" / name).chmod(0o755)
    require(b"--stage-input" in (root / "bin/nit").read_bytes(), "guest nit lacks source staging")
    # PID 1 uses only this pinned copy. Unprivileged build inputs are
    # independently verified and extracted in each guest by UID 1002.
    tool = build.unpack(source, choice, request, "tool", work / "verified-tool")
    busybox = tool / "bin/busybox"
    require(stat.S_ISREG(busybox.lstat().st_mode) and image.sha(busybox) == ram_lab.BUSYBOX[system],
            "unexpected guest BusyBox")
    for src, name in ((busybox, "bin/busybox"), (BOOT / "init", "init"), (BOOT / "prepare", "bin/prepare"),
                      (LAB / "machine", "bin/machine"), (ROOT / "boot/final", "bin/final")):
        executable(src, root / name)
    (root / "bin/sh").symlink_to("busybox")
    (root / "bin/ninitctl").symlink_to("ninit")
    (root / "etc/nixith/tool").write_text(str(choice.base.tool) + "\n")
    pack_tree(root, work / "base.cpio")
    return guest.kernel


def pack_tree(root, target):
    require(not any(p.lstat().st_mode & 0o6000 for p in root.rglob("*")), "unexpected set-ID file")
    image.cpio(root, target)
    require(target.stat().st_size % 512 == 0, "missing newc padding")


def node_tree(work, source, step, base):
    """Compile exactly one fixed ninit graph. Never load a service from a ZIP."""
    folder = work / ("node-" + step.node)
    for name in ("bin", "input", "etc/nixith", "meta", step.out.lstrip("/")):
        (folder / name).mkdir(parents=True)
    etc = folder / "etc/nixith"
    (etc / "output").write_text(step.out + "\n")
    if step.node in ("c", "header"):
        require(base and step.env["NX_XXD"] == base.out, "changed intermediate path")
        (etc / "base").write_text(base.out + "\n")
        (etc / "base-archive").write_text(base.archive + "\n")
    if step.node in ("hex", "c"):
        (etc / "variant").write_text(str(int(step.node == "c")) + "\n")
    meta = step.target.fixture if step.node == "xxd" else source / "meta"
    for name in FILES:
        raw = kit.raw(meta / name)
        if step.node == "xxd" and name.endswith(".pub"):
            require(digest(raw) == getattr(step.target, name[:-4] + "_key"), "untrusted base recipe")
        path = folder / "meta" / name
        path.write_bytes(raw)
        path.chmod(0o444)
    _, argv, scripts, _ = build.SETUPS[step.node]
    for name, contents in step.inputs(source):
        (folder / "input" / name).symlink_to("/kit/inputs/" + digest(contents))
    executable(scripts / "inspect", folder / "bin/inspect")
    text = (LAB / "services.nith.in").read_text()
    start = "service compile-xxd {"
    require(text.count(start) == 1, "changed source service names")
    text = text.replace(start, start + "\n    requires = [authenticate-inputs]")
    cmd = [str(step.target.tool / "bin/busybox"), *argv]
    text = text.replace("@EXEC@", json.dumps(cmd))
    text = text.replace("@ENV@", json.dumps([f"{k}={v}" for k, v in sorted(step.env.items())]))
    entry = work / (step.node + ".nith")
    entry.write_text((BOOT / "prepare.nith").read_text() + "\n" + text)
    image.run(kit.NITH, "compile", entry, etc / "services")
    image.run(kit.TOOLS / "ninit", "--check", etc / "services")
    pack_tree(folder, work / (step.node + ".cpio"))


def package(work, args, candidate):
    files, kits = {}, {}
    for name in portable.SCRIPTS:
        files[name] = ROOT / "tools" / ("source_builder.py" if name == "__main__.py" else name)
    for system in portable.SYSTEMS:
        directory = work / system
        directory.mkdir()
        known = {}
        for example in portable.EXAMPLES:
            key = f"{system}/{example}.zip"
            data = kit.raw(args.kits / key, 7 << 20)
            copied = directory / (example + ".zip")
            kit.write(copied, data)
            source = directory / example
            kit.receive(copied, source)
            pin = kit.raw(args.kits / system / (example.removesuffix("-reuse") + ".lock"))
            choice, request, inputs = kit.checked(source, pin)
            steps = build.reviewed(source, choice)
            require(choice.system == system and tuple(s.node for s in steps) ==
                    portable.JOBS[example.removesuffix("-reuse")], "unexpected kit for " + key)
            require((steps[0].archive in inputs) == example.endswith("-reuse"), "wrong cache state")
            selected = kit.plan(source, choice, request, "--print-lock", "--require-build-lock",
                                source / "build.lock")
            kits[key] = {"selection": selected.decode("ascii"),
                         "outputs": [[s.node, s.out, s.expected, s.size] for s in steps]}
            files[key] = copied
            if example == "hex":
                kernel = guest_tree(directory, system, source, choice, request, args)
                files[system + "/" + portable.KERNEL[system]] = kernel
                files[system + "/base.cpio"] = directory / "base.cpio"
            for step in steps:
                if step.node in known:
                    require(step == known[step.node], "inconsistent node across choices")
                    continue
                require(not example.endswith("-reuse"), "missing fresh reference build")
                node_tree(directory, source, step, known.get("xxd"))
                known[step.node] = step
                name = step.node + ".cpio"
                files[system + "/" + name] = directory / name
            print("Checked", key, flush=True)
    require(set(files) == set(portable.LIMITS), "unexpected package contents")
    index = work / portable.INDEX
    index.write_bytes(portable.manifest({name: image.sha(path) for name, path in files.items()}, kits))
    with zipfile.ZipFile(candidate, "x", allowZip64=False) as archive:
        for name, path in sorted(files.items()):
            write(archive, name, path)
        write(archive, portable.INDEX, index)
    with zipfile.ZipFile(candidate) as archive:
        hashes, kits = portable.validate(archive)
        for key in hashes:
            contents = portable.payload(archive, hashes, key)
            if key in kits:
                portable.select(hashes, kits, key, contents)
    candidate.chmod(0o400)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for arg in ("kits", "arm-nit", "arm-nith", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build as an ordinary user")
    os.umask(0o022)
    output = kit.new_destination(args.output)
    with tempfile.TemporaryDirectory(prefix=".nx-builder-", dir=output.parent) as tmp:
        work = Path(tmp).resolve(strict=True)
        candidate = work / "source-builder.pyz"
        package(work, args, candidate)
        personal.publish(candidate, output)
    print(image.sha(output), output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError, zipfile.BadZipFile) as error:
        sys.exit(f"make-source-builder: {error}")
