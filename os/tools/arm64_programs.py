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


def compile_programs(tools, work, stage, *, with_export=False, only=None, reuse_init=None):
    # No host package search paths from RUSTFLAGS, CPATH or LD_LIBRARY_PATH.
    env = dict(PATH=os.environ.get("PATH", os.defpath), TMPDIR=str(work), LC_ALL="C")
    if reuse_init is not None:
        if only or reuse_init.is_symlink() or not reuse_init.is_file() or not os.access(reuse_init, os.X_OK):
            raise ValueError("use a regular ARM64 ninit executable for a full build")
        shutil.copy(reuse_init, stage / "ninit")
        check_binary(stage / "ninit", env)
    elif only in (None, "user"):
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
    programs = [
        ("ninit", image.ninit, "ninit/main.rs", ["-C", f"link-arg={work}/linux.o"]),
        ("nith", image.ninit, "src/main.rs", []),
    ]
    if only == "home":
        programs = [("home", image.source, "home/main.rs", [])]
    elif only in ("profile", "source-lab"):
        # The interactive lab reuses the already built source-image nit,
        # but neither its Nith compiler nor its client has test interrupts.
        flags_profile = ["--cfg", "user_profile"]
        if only == "source-lab":
            flags_profile += ["--cfg", "source_profile"]
        programs = [
            ("nith", image.ninit, "src/main.rs", []),
            ("nixith", image.source, "system/main.rs", flags_profile),
        ]
    elif only == "access":
        # Compile the same pure Nith parser and schema for the target.
        schema = work / "libnith_lang.rlib"
        ninit = image.ninit.resolve(strict=True)
        sp.run([os.environ.get("RUSTC", "rustc"), *flags, "--crate-name", "nith_lang",
                "--crate-type", "rlib", "--remap-path-prefix", f"{ninit}=/src/nith",
                ninit / "src/language.rs", "-o", schema], env=env, check=True)
        dep = ["--extern", f"nith_lang={schema}"]
        programs = [
            ("doas-rs", image.source, "access/main.rs", dep),
            ("doas-rs-tests", image.source, "access/main.rs", [*dep, "--test"]),
        ]
    elif only == "nit-stage":
        # Guest input verification and private staging, without test hooks.
        programs = [("nit", image.nit, "src/main.rs", ["--cfg", 'feature="source-image"'])]
    elif only == "source-profile":
        # Only the disposable lab has a source-image client and interruption points.
        programs = [
            ("nit", image.nit, "src/main.rs", ["--cfg", 'feature="source-image"']),
            ("nith", image.ninit, "src/main.rs", ["--cfg", "test_interrupts"]),
            ("nixith", image.source, "system/main.rs",
             ["--cfg", "user_profile", "--cfg", "source_profile", "--cfg", "test_interrupts"]),
        ]
    elif only == "user":
        # A regular user session has no system installer or root Nith client.
        programs.append(("nit", image.nit, "src/main.rs", []))
    else:
        programs.append(("nit", image.nit, "src/main.rs", ["--cfg", 'feature="offline-profile"']))
        programs.append(("nixith", image.source, "system/main.rs", []))
    if with_export:
        programs.append(("nixith-export", image.source, "system/main.rs", ["--cfg", "project_export"]))
    for name, tree, entry, extra in programs:
        if (only not in (None, "user", "profile", "source-profile", "source-lab", "access", "nit-stage") and name != only) or (reuse_init is not None and name == "ninit"):
            continue
        tree = tree.resolve(strict=True)
        dst = stage / name
        print(f"Compiling {name} for {TARGET}", flush=True)
        sp.run([os.environ.get("RUSTC", "rustc"), *flags, "--crate-name", name.replace("-", "_"),
                "--remap-path-prefix", f"{tree}=/src/{name}", *extra, tree / entry, "-o", dst],
               env=env, check=True)
        check_binary(dst, env)


def build(toolchain, output, *, with_export=False, only=None, reuse_init=None):
    if only and (only not in ("nit", "nit-stage", "nith", "home", "user", "profile", "source-profile", "source-lab", "access") or with_export or reuse_init):
        raise ValueError("choose a single client, a user session, or a full ARM64 build")
    if os.path.lexists(output):
        raise ValueError(f"choose a new output directory: {output}")
    toolchain = toolchain.resolve(strict=True)
    output = output.absolute()
    with tempfile.TemporaryDirectory(prefix=".arm64-programs-", dir=output.parent) as tmp:
        work = Path(tmp)
        stage = work / "programs"
        stage.mkdir()
        compile_programs(toolchain, work, stage, with_export=with_export, only=only, reuse_init=reuse_init)
        image.publish(stage, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", type=Path, default=image.source / "build/arm-toolchain")
    parser.add_argument("--output", type=Path, required=True, metavar="NEW_DIR")
    parser.add_argument("--reuse-init", type=Path, help="copy an existing trusted ARM64 ninit instead of compiling PID 1")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--with-export", action="store_true",
                      help="also build a separate nixith-export for the explicit --export preview")
    mode.add_argument("--nit-only", dest="only", action="store_const", const="nit", help=argparse.SUPPRESS)
    mode.add_argument("--only", choices=("nit", "nit-stage", "nith", "home", "user", "profile", "source-profile", "source-lab", "access"),
                      help="build one client, the base user session, or user profile tools")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    try:
        build(options.toolchain, options.output, with_export=options.with_export, only=options.only,
              reuse_init=options.reuse_init)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"arm64-programs: {error}")
