#!/usr/bin/env python3
"""Build a diskless ARM64 Linux 7.4.0 Image and export its userspace headers.

Supply the pinned local tarball. With --from-build, inspect an existing
KBUILD_OUTPUT read-only instead of compiling. Never install on the host.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess as sp
import sys
import tempfile

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent))
from kernel import build as linux  # noqa: E402
from tools import arm64_programs, arm64_runtime as runtime  # noqa: E402

fragment = here / "arm64.config"
prefix = arm64_programs.TARGET + "-"
pin = linux.pins[linux.archive]
# Linux 7.4.0 arm64 "make headers", ordered by path components, each
# relative path followed by NUL and the 32-byte SHA-256 of that file.
header_pin = "9bf058ae5590cabfb75fc9f4cff94e94c46edfc2f19f80c8bd8373563e424ac8"


def regular(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"expected a regular file: {path}")
    return path


def check_config(config):
    settings = linux.options(regular(config))
    required = dict(linux.options(fragment), CONFIG_ARM64="y", CONFIG_CC_IS_CLANG="y",
                    CONFIG_AS_IS_LLVM="y", CONFIG_LD_IS_BFD="y")
    missing = [k for k, v in required.items() if settings.get(k) != v]
    if not settings.get("CONFIG_CC_VERSION_TEXT"):
        missing.append("CONFIG_CC_VERSION_TEXT")
    if missing:
        raise ValueError(f"unavailable ARM64 settings: {missing}")
    return settings


def wrapper(path, command, library):
    # The host compiler, clang and the cross linker need distinct libraries.
    script = "#!/bin/sh\n"
    if library:
        script += f"export LD_LIBRARY_PATH={shlex.quote(str(library))}\n"
    path.write_text(script + f'exec {shlex.quote(str(command))} "$@"\n')
    path.chmod(0o700)


def compile_kernel(work, tools, jobs):
    wrappers = work / "bin"
    wrappers.mkdir()
    clang = shutil.which(os.environ.get("CLANG", "clang"))
    hostcc = shutil.which(os.environ.get("HOSTCC", "cc"))
    if not clang or not hostcc:
        raise ValueError("set CLANG and HOSTCC to the local compilers")
    wrapper(wrappers / "clang", clang, os.environ.get("CLANG_LIB"))
    for binary in (tools / "binutils/bin").glob(prefix + "*"):
        arm64_programs.cross_wrapper(tools, binary, wrappers / binary.name)
    if not (wrappers / (prefix + "ld")).exists():
        raise ValueError(f"missing cross linker in {tools}/binutils/bin")

    out = work / "out"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("KBUILD_", "KCONFIG_"))
           and k not in ("LD_LIBRARY_PATH", "RUSTFLAGS", "MAKEFLAGS", "MAKEOVERRIDES",
                         "MFLAGS", "GNUMAKEFLAGS", "LOCALVERSION", "LLVM")}
    env.update(KCONFIG_ALLCONFIG=str(fragment), KBUILD_OUTPUT=str(out),
               KBUILD_BUILD_TIMESTAMP="Mon Dec 28 00:00:00 UTC 2026",
               KBUILD_BUILD_USER="nixith", KBUILD_BUILD_HOST="vm", KBUILD_BUILD_VERSION="1",
               PATH=str(wrappers) + os.pathsep + env["PATH"], PYTHONDONTWRITEBYTECODE="1")
    cmd = ["make", f"-j{jobs}", "-C", work / "linux-7.4", f"CC={wrappers}/clang",
           f"HOSTCC={hostcc}", "ARCH=arm64", f"CROSS_COMPILE={wrappers / prefix}", "LLVM_IAS=1"]
    sp.run([*cmd, "allnoconfig"], check=True, env=env)
    check_config(out / ".config")
    # 'headers' creates the UAPI tree in out/usr/include. No host installation.
    sp.run([*cmd, "headers"], check=True, env=env)
    sp.run([*cmd, "Image"], check=True, env=env)
    return out


def headers(source, dest):
    if not stat.S_ISDIR(source.lstat().st_mode):
        raise ValueError("expected exported ARM64 headers")
    digest = hashlib.sha256()
    count = 0
    for item in sorted(source.rglob("*")):
        if item.is_symlink():
            raise ValueError(f"unexpected link in exported headers: {item}")
        if item.suffix != ".h":
            continue  # Discard Kbuild's .cmd files with absolute work paths.
        rel = item.relative_to(source)
        target = dest / rel
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(regular(item), target)
        digest.update(os.fsencode(rel) + b"\0" + bytes.fromhex(runtime.sha(target)))
        count += 1
    arm64_programs.check_headers(dest)
    if digest.hexdigest() != header_pin:
        raise ValueError("incomplete or modified Linux 7.4.0 ARM64 headers")
    return dict(count=count, sha256=digest.hexdigest())


def save(out, destination, imported):
    if regular(out / "include/config/kernel.release").read_text().strip() != runtime.VERSION:
        raise ValueError("expected Linux 7.4.0 KBUILD_OUTPUT")
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / "kernel"
        stage.mkdir()
        shutil.copyfile(regular(out / ".config"), stage / ".config")
        settings = check_config(stage / ".config")
        shutil.copyfile(regular(out / "arch/arm64/boot/Image"), stage / "Image")
        runtime.kernel_check(stage / "Image")
        metadata = dict(arch="arm64", release=runtime.VERSION, source=pin,
                        from_build=imported, fragment=runtime.sha(fragment),
                        config=runtime.sha(stage / ".config"), kernel=runtime.sha(stage / "Image"),
                        compiler=settings["CONFIG_CC_VERSION_TEXT"].strip('"'),
                        headers=headers(out / "usr/include", stage / "include"))
        (stage / "provenance.json").write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n")
        linux.image.publish(stage, destination)
        print(f"Saved ARM64 Linux {runtime.VERSION} {metadata['kernel']} at {destination}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="pinned linux-7.4.tar.xz")
    parser.add_argument("--toolchain", type=Path, default=here.parent / "build/arm-toolchain")
    parser.add_argument("--output", type=Path, required=True, metavar="NEW_DIR")
    parser.add_argument("--from-build", type=Path, metavar="KBUILD_OUTPUT",
                        help="check and export an existing trusted build without recompiling")
    parser.add_argument("-j", "--jobs", type=int, default=5)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid() or not 1 <= args.jobs <= 32:
        parser.error("build as a regular user with 1 to 32 jobs")
    destination = args.output.absolute()
    if os.path.lexists(destination):
        parser.error("choose a new output directory")
    regular(args.source)
    if args.from_build:
        if runtime.sha(args.source) != pin:
            parser.error("wrong SHA-256 for the Linux 7.4 archive")
        out = args.from_build.resolve(strict=True)
        if destination.resolve().is_relative_to(out):
            parser.error("choose an output outside the existing build")
        save(out, destination, True)
        return
    with tempfile.TemporaryDirectory(prefix="nixith-arm64-linux-") as tmp:
        work = Path(tmp).resolve()
        source = work / linux.archive
        shutil.copyfile(args.source, source)
        if runtime.sha(source) != pin:
            raise ValueError("wrong SHA-256 for the Linux 7.4 archive")
        sp.run(["tar", "-xf", source, "--no-same-owner", "-C", work], check=True)
        out = compile_kernel(work, args.toolchain.resolve(strict=True), args.jobs)
        save(out, destination, False)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"arm64-kernel: {error}")
