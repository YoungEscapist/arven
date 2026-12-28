#!/usr/bin/env python3
"""Cross-compile the native ARM64 guest programs from a local toolchain."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess as sp
import sys
import tempfile

if __package__:
    from . import image
else:
    import image


TARGET = "aarch64-unknown-linux-gnu"
INTERPRETER = "/lib/nixith/ld-linux-aarch64.so.1"
HOST_LIBRARIES = ("libc.so.6", "libm.so.6", "libpthread.so.0", "libgcc_s.so.1", "libstdc++.so.6", "libz.so.1")


def check_headers(include):
    definitions = (include / "linux/version.h").read_text().splitlines()
    required = ("VERSION_MAJOR 7", "VERSION_PATCHLEVEL 4", "VERSION_SUBLEVEL 0", "VERSION_CODE 459776")
    if any(f"#define LINUX_{value}" not in definitions for value in required):
        raise ValueError(f"expected Linux 7.4.0 headers at {include}")


def check_binary(path, env):
    # Inspect the ELF without loading guest code or running ldd.
    with path.open("rb") as binary:
        header = binary.read(20)
    if header[:7] != b"\x7fELF\x02\x01\x01" or header[16:20] != b"\x03\0\xb7\0":
        raise ValueError(f"expected an AArch64 PIE at {path}")
    for option, expected in (("--print-interpreter", INTERPRETER), ("--print-rpath", "/lib/nixith")):
        actual = sp.check_output(["patchelf", option, path], env=env, text=True).strip()
        if actual != expected:
            raise ValueError(f"unexpected {option} for {path.name}: {actual!r}")


def compile_adapter(tools, work, env):
    include = tools / "kernel/include"
    check_headers(include)
    clang = shutil.which(os.environ.get("CLANG", "clang"))
    if not clang:
        raise ValueError("set CLANG to the local clang executable")
    compiler = [clang]
    if os.environ.get("CLANG_LIB"):
        loader = sp.check_output(["patchelf", "--print-interpreter", clang], env=env, text=True).strip()
        compiler = [loader, "--library-path", os.environ["CLANG_LIB"], clang]
    cc = os.environ.get("HOSTCC", "cc")
    builtin = sp.check_output([cc, "-print-file-name=include"], env=env, text=True).strip()
    if not Path(builtin).is_absolute() or not Path(builtin).is_dir():
        raise ValueError("HOSTCC must provide its compiler include directory")
    sp.run([*compiler, f"--target={TARGET}", "-march=armv8-a", "-fPIC", "-nostdinc",
            "-O2", "-Wall", "-Wextra", "-Werror", "-isystem", include,
            "-isystem", tools / "glibc-headers", "-isystem", builtin,
            "-c", image.ninit / "ninit/linux.c", "-o", work / "linux.o"], env=env, check=True)


def cross_wrapper(tools, binary, output):
    """Run one cross tool with its private host libraries, never with target libc."""
    host = tools / "host-lib"
    pin = tools / "arm64-inputs.json"
    libraries = tools / "binutils/lib"
    script = "#!/bin/sh\n"
    if os.path.lexists(host) or (pin.exists() and "host-glibc" in json.loads(pin.read_bytes())):
        # A partial new kit must fail instead of silently using the host store.
        loader = host / "ld-linux-x86-64.so.2"
        if host.is_symlink() or loader.is_symlink() or not loader.is_file() or not os.access(loader, os.X_OK):
            raise ValueError(f"missing private x86-64 loader in {host}")
        for name in HOST_LIBRARIES:
            path = host / name
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"missing private x86-64 library: {name}")
        if any(c in str(tools) for c in ":;$"):
            raise ValueError("the toolkit path contains a dynamic-loader separator or token")
        script += "unset LD_LIBRARY_PATH LD_PRELOAD LD_AUDIT\n"
        cmd = [str(loader), "--inhibit-cache", "--inhibit-rpath", "",
               "--library-path", f"{libraries}:{host}", str(binary)]
    else:
        # Existing local toolchains predate the separate x86-64 runtime.
        script += f"export LD_LIBRARY_PATH={shlex.quote(str(libraries))}\n"
        cmd = [str(binary)]
    output.write_text(script + f'exec {shlex.join(cmd)} "$@"\n')
    output.chmod(0o700)


def compile_programs(tools, work, stage, *, with_export=False, nit_only=False):
    # No host package search paths from RUSTFLAGS, CPATH or LD_LIBRARY_PATH.
    env = dict(PATH=os.environ.get("PATH", os.defpath), TMPDIR=str(work), LC_ALL="C")
    if not nit_only:
        compile_adapter(tools, work, env)
    # Scope the cross binutils shared libraries to the linker subprocess alone.
    linker = work / "ld"
    ld = tools / f"binutils/bin/{TARGET}-ld"
    cross_wrapper(tools, ld, linker)

    lib = tools / "lib"
    flags = ["--edition=2021", "--target", TARGET, "--sysroot", tools / "sysroot",
             "-Dwarnings", "-C", "strip=debuginfo", "-C", "opt-level=2",
             "-C", f"linker={linker}", "-C", "linker-flavor=ld", "-L", f"native={lib}"]
    for arg in (f"--dynamic-linker={INTERPRETER}", "--disable-new-dtags", "-rpath=/lib/nixith",
                lib / "Scrt1.o", lib / "crti.o", lib / "libc_nonshared.a", lib / "crtn.o",
                f"-rpath-link={lib}"):
        flags.extend(["-C", f"link-arg={arg}"])
    programs = (
        ("ninit", image.ninit, "ninit/main.rs", ["-C", f"link-arg={work}/linux.o"]),
        ("nith", image.ninit, "src/main.rs", []),
        ("nit", image.nit, "src/main.rs", ["--cfg", 'feature="offline-profile"']),
        ("nixith", image.source, "system/main.rs", []),
    )
    if with_export:
        programs += (("nixith-export", image.source, "system/main.rs", ["--cfg", "project_export"]),)
    for name, tree, entry, extra in programs:
        if nit_only and name != "nit":
            continue
        tree = tree.resolve(strict=True)
        dst = stage / name
        print(f"Compiling {name} for {TARGET}", flush=True)
        sp.run([os.environ.get("RUSTC", "rustc"), *flags, "--crate-name", name.replace("-", "_"),
                "--remap-path-prefix", f"{tree}=/src/{name}", *extra, tree / entry, "-o", dst],
               env=env, check=True)
        check_binary(dst, env)


def build(toolchain, output, *, with_export=False, nit_only=False):
    if os.path.lexists(output):
        raise ValueError(f"choose a new output directory: {output}")
    toolchain = toolchain.resolve(strict=True)
    output = output.absolute()
    with tempfile.TemporaryDirectory(prefix=".arm64-programs-", dir=output.parent) as tmp:
        work = Path(tmp)
        stage = work / "programs"
        stage.mkdir()
        compile_programs(toolchain, work, stage, with_export=with_export, nit_only=nit_only)
        image.publish(stage, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", type=Path, default=image.source / "build/arm-toolchain")
    parser.add_argument("--output", type=Path, required=True, metavar="NEW_DIR")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--with-export", action="store_true",
                      help="also build a separate nixith-export for the explicit --export preview")
    mode.add_argument("--nit-only", action="store_true",
                      help="build only the native offline package client, without compiling PID 1 or Nith")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    try:
        build(options.toolchain, options.output, with_export=options.with_export, nit_only=options.nit_only)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"arm64-programs: {error}")
