#!/usr/bin/env python3
"""Build a Linux 7.4 x86-64 relink workspace once, then produce fresh VM kernels."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools"))
import image
import workstation_kernel as kit

BOOT = "arch/x86/boot/bzImage"
CONFIG = HERE / "workstation.config"
RELEASE = "include/config/kernel.release"
REQUIRED = ("X86_64", "X86_KERNEL_IBT", "CC_IS_GCC", "LD_IS_BFD", "RANDOMIZE_BASE", "KALLSYMS_ALL",
            "RELOCATABLE", "EFI_STUB", "STRICT_KERNEL_RWX", "STRICT_MODULE_RWX", "RD_ZSTD")


def environment():
    env = dict(os.environ, KBUILD_BUILD_TIMESTAMP="Mon Dec 28 00:00:00 UTC 2026",
               KBUILD_BUILD_USER="nixith", KBUILD_BUILD_HOST="vm", KBUILD_BUILD_VERSION="1",
               LC_ALL="C", NIX_HARDENING_ENABLE="", NIX_DONT_SET_RPATH="1")
    # The Workstation profile is native x86-64 with GCC and GNU binutils.
    # Do not let a previous cross build silently select an ARM or LLVM toolchain.
    for key in ("KBUILD_OUTPUT", "KCONFIG_ALLCONFIG", "KCONFIG_CONFIG", "KBUILD_EXTMOD",
                "KBUILD_EXTMOD_OUTPUT", "ARCH", "SUBARCH", "CROSS_COMPILE", "LLVM", "LLVM_IAS",
                "CC", "LD", "AS", "AR", "NM", "OBJCOPY", "OBJDUMP", "STRIP", "HOSTCC", "HOSTCXX",
                "LOCALVERSION", "MAKEFLAGS", "MAKEOVERRIDES", "MFLAGS", "GNUMAKEFLAGS"):
        env.pop(key, None)
    if env.get("OPENSSL"):
        env["PATH"] = str(Path(env["OPENSSL"]).parent) + os.pathsep + env["PATH"]
    return env


def validate(base):
    kit.own(base, True)
    if (image.sha(CONFIG) != kit.PROFILE or image.sha(base / "defconfig") != kit.PROFILE
            or (base / RELEASE).read_text() != kit.VERSION + "\n"
            or image.kernel_version(base / BOOT) != kit.VERSION):
        raise ValueError("expected the matching Linux 7.4.0 Workstation build")
    cfg = set((base / ".config").read_text().splitlines())
    if (any("CONFIG_" + key + "=y" not in cfg for key in REQUIRED)
            or 'CONFIG_MODULE_SIG_KEY=""' not in cfg
            or cfg.intersection({"CONFIG_LIVEPATCH=y", "CONFIG_KLP_BUILD=y", "CONFIG_LTO_CLANG=y"})):
        raise ValueError("invalid kernel relink configuration")
    if any(p.suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".pk8", ".priv"}
           for p in base.rglob("*")):
        raise ValueError("private keys must never be copied into a relink tree")


def prepare(archive, work, jobs):
    if not 1 <= jobs <= 64 or image.sha(archive) != kit.SOURCE or image.sha(CONFIG) != kit.PROFILE:
        raise ValueError("expected the pinned Linux 7.4 archive and Workstation config")
    work.mkdir(mode=0o700, parents=True)
    env = environment()
    src, base = work / "linux-7.4", work / "base"
    sp.run(["tar", "-xf", archive, "--no-same-owner", "-C", work], check=True)
    base.mkdir(mode=0o700)
    shutil.copyfile(CONFIG, base / ".config")
    make = ["make", "-C", src, f"O={base}", "ARCH=x86", "-j" + str(jobs)]
    for target in (["olddefconfig"], ["savedefconfig"], ["bzImage", "modules"]):
        sp.run([*make, *target], env=env, stdin=sp.DEVNULL, check=True)
    validate(base)


def stage_modules(base, root):
    dest = root / "lib/modules" / kit.VERSION
    for row in (base / "modules.order").read_text().splitlines():
        p = Path(row)
        if p.is_absolute() or ".." in p.parts or p.suffix != ".o":
            raise ValueError("unexpected Kbuild module name")
        module = p.with_suffix(".ko")
        target = dest / "kernel" / module
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(base / module, target)
    for name in ("modules.order", "modules.builtin", "modules.builtin.modinfo"):
        shutil.copyfile(base / name, dest / name)
    sp.run(["depmod", "-b", root, kit.VERSION], check=True)
    # The guest uses a fixed driver allowlist. It needs no aliases or depmod caches.
    for path in dest.iterdir():
        if path.name not in ("kernel", "modules.dep"):
            path.unlink()
    return dest


def initcalls(folder):
    names = []
    with (folder / "System.map").open() as stream:
        for line in stream:
            fields = line.split()
            if len(fields) >= 3 and fields[2].startswith("__initcall__"):
                names.append(fields[2])
    if not names:
        raise ValueError("missing initcall order")
    return hashlib.sha256(("\n".join(names) + "\n").encode()).hexdigest()


def export(base, variant, dest, tool):
    validate(base)
    validate(variant)
    if any(image.sha(base / name) != image.sha(variant / name)
           for name in (".config", "Module.symvers", "modules.order")):
        raise ValueError("incompatible build trees")
    order = initcalls(base)
    if order != initcalls(variant):
        raise ValueError("initcall order changed")
    sp.run([tool, "verify-layout", base / "System.map", variant / "System.map"], check=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".kernel-") as tmp:
        tmp = Path(tmp)
        stage = tmp / "ready"
        stage.mkdir(mode=0o700)
        modules = stage_modules(base, tmp)
        (stage / "modules").mkdir()
        modules.rename(stage / "modules" / kit.VERSION)
        shutil.copyfile(variant / BOOT, stage / "bzImage")
        meta = dict(source=kit.SOURCE, profile=kit.PROFILE, config=image.sha(base / ".config"),
                    kernel=image.sha(stage / "bzImage"), base=image.sha(base / BOOT),
                    modules=kit.modules_digest(stage / "modules" / kit.VERSION), initcalls=order,
                    map=image.sha(variant / "System.map"))
        (stage / "KERNEL.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
        kit.check(stage)
        image.publish(stage, dest)
    print(f"KernShuffle · Linux {kit.VERSION} · {meta['kernel']}  {dest}")


def relink(work, output, tool, previous=None):
    if os.path.lexists(output):
        raise ValueError("choose a new kernel directory")
    base = work / "base"
    src = work / "linux-7.4"
    kit.own(work, True)
    kit.own(src, True)
    validate(base)
    if (base / "source").resolve(strict=True) != src:
        raise ValueError("unexpected source link in the kernel workspace")
    if previous is not None:
        export(base, previous, output, tool)
        return
    with tempfile.TemporaryDirectory(dir=work, prefix=".relink-") as tmp:
        variant = Path(tmp) / "build"
        sp.run(["cp", "-a", "--reflink=auto", "--", base, variant], check=True)
        with (variant / ".nixith-relink").open("x") as marker:
            marker.write("nixith-workstation-7.4.0\n")
        sp.run([tool, "relink", src, variant], check=True, env=environment())
        export(base, variant, output, tool)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_subparsers(dest="mode", required=True)
    setup = mode.add_parser("prepare")
    setup.add_argument("archive", type=Path)
    setup.add_argument("work", type=Path)
    setup.add_argument("-j", "--jobs", type=int, default=4)
    cmd = mode.add_parser("relink")
    cmd.add_argument("work", type=Path)
    cmd.add_argument("output", type=Path)
    cmd.add_argument("--tool", type=Path, default=HERE.parents[1] / "build/kernshuffle")
    cmd.add_argument("--from-build", type=Path, help="verify and export a trusted, already relinked tree")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build as an ordinary user")
    os.umask(0o077)
    work = args.work.absolute()
    if args.mode == "prepare":
        prepare(args.archive.absolute(), work, args.jobs)
    else:
        relink(work.resolve(strict=True), args.output.absolute(), args.tool.resolve(strict=True), args.from_build)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"kernshuffle: {error}")
