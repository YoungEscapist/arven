#!/usr/bin/env python3
"""Stage pinned ARM64 build inputs via nit alone. Network access is opt-in."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile

import image
from build_inputs import NIX32, check_file, component, locate, unpack, validate_pin  # noqa: F401


PINS = image.source / "kernel/arm64-inputs.json"
TARGET = "aarch64-unknown-linux-gnu"
KEYS = {"arm-busybox", "binutils-cross", "rust-std", "arm-glibc", "arm-glibc-dev",
        "arm-libgcc", "arm-libsodium", "arm-zstd-lib",
        "host-glibc", "host-libgcc", "host-libstdcxx", "host-zlib"}


def pins():
    data = json.loads(PINS.read_bytes())
    if not isinstance(data, dict) or set(data) != KEYS:
        raise ValueError("unexpected toolchain inputs")
    for item in data.values():
        validate_pin(item)
    return data


def populate(objects, stage):
    def tree(key, name):
        return component(objects[key], name, directory=True)

    def put(key, name, out):
        shutil.copy(component(objects[key], name), stage / out)

    stage.mkdir(mode=0o700)
    (stage / "guest").mkdir()
    put("arm-busybox", "bin/busybox", "guest/busybox")
    # These x86-64 libraries are only for running binutils on the build host.
    # Do not let them enter the target linker search path or initramfs.
    (stage / "host-lib").mkdir()
    for name in ("ld-linux-x86-64.so.2", "libc.so.6", "libm.so.6", "libpthread.so.0"):
        put("host-glibc", "lib/" + name, "host-lib/" + name)
    put("host-libgcc", "lib/libgcc_s.so.1", "host-lib/libgcc_s.so.1")
    put("host-libstdcxx", "lib/libstdc++.so.6.0.36", "host-lib/libstdc++.so.6")
    put("host-zlib", "lib/libz.so.1.4", "host-lib/libz.so.1")
    objects["binutils-cross"].rename(stage / "binutils")
    sysroot = stage / "sysroot/lib/rustlib"
    sysroot.mkdir(parents=True)
    tree("rust-std", f"lib/rustlib/{TARGET}").rename(sysroot / TARGET)
    # glibc.dev contains absolute symlinks to external headers. The only
    # Linux UAPI headers in this build come from the separate 7.4.0 Image.
    headers = tree("arm-glibc-dev", "include")
    libc = stage / "glibc-headers"
    libc.mkdir()
    for path in headers.rglob("*"):
        dest = libc / path.relative_to(headers)
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            dest.mkdir(exist_ok=True, parents=True)
        elif stat.S_ISREG(mode):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, dest)
        elif not stat.S_ISLNK(mode):
            raise ValueError("unexpected glibc header type")
    if any((libc / name).exists() for name in ("asm", "linux", "asm-generic")):
        raise ValueError("unexpected external kernel headers")
    lib = stage / "lib"
    lib.mkdir()
    for name in ("libc.so.6", "libm.so.6", "libdl.so.2", "librt.so.1", "libutil.so.1", "libpthread.so.0",
                 "ld-linux-aarch64.so.1", "libc_nonshared.a", "Scrt1.o", "crti.o", "crtn.o"):
        put("arm-glibc", "lib/" + name, "lib/" + name)
    put("arm-libgcc", "lib/libgcc_s.so.1", "lib/libgcc_s.so.1")
    put("arm-libsodium", "lib/libsodium.so.26.4.0", "lib/libsodium.so.26")
    put("arm-zstd-lib", "lib/libzstd.so.1.6.0", "lib/libzstd.so.1")
    for path in lib.glob("lib*.so.*"):
        (lib / (path.name.split(".so.", 1)[0] + ".so")).symlink_to(path.name)
    for path in stage.rglob("*"):
        if path.is_symlink() and (os.path.isabs(os.readlink(path))
                                  or not path.resolve(strict=True).is_relative_to(stage)):
            raise ValueError(f"external toolchain link: {path.name}")
    shutil.copyfile(PINS, stage / "arm64-inputs.json")


def build(output, cli, inputs, fetch):
    output = output.absolute()
    parent = output.parent.resolve(strict=True)
    dest = parent / output.name
    cache_root = inputs.resolve()
    if fetch and cache_root.is_relative_to("/nix"):
        raise ValueError("choose a writable input cache outside /nix")
    if (os.path.lexists(dest) or dest.is_relative_to("/nix") or cache_root.is_relative_to(dest)
            or dest.is_relative_to(cache_root)):
        raise ValueError("choose a new output directory outside /nix, separate from the input cache")
    with tempfile.TemporaryDirectory(prefix=".arm64-tools-", dir=parent) as tmp:
        work = Path(tmp)
        stage = work / "tools"
        objects = {key: unpack(key, pin, cli, inputs, fetch, work) for key, pin in pins().items()}
        populate(objects, stage)
        image.publish(stage, dest)
    print("Prepared", dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, metavar="NEW_DIR")
    parser.add_argument("--inputs", type=Path, default=image.source / "build/arm-inputs")
    parser.add_argument("--nit", type=Path, default=image.nit / "target/native-cache/release/nit")
    parser.add_argument("--fetch", action="store_true", help="download only missing inputs to the local cache")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    try:
        build(args.output, args.nit, args.inputs.absolute(), args.fetch)
    except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(f"arm64-toolchain: {error}")
