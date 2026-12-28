#!/usr/bin/env python3
"""Stage pinned ARM64 build inputs via nit alone. Network access is opt-in."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess as sp
import sys
import tempfile

import cache
import image


PINS = image.source / "kernel/arm64-inputs.json"
TARGET = "aarch64-unknown-linux-gnu"
KEYS = {"arm-busybox", "binutils-cross", "rust-std", "arm-glibc", "arm-glibc-dev",
        "arm-libgcc", "arm-libsodium", "arm-zstd-lib",
        "host-glibc", "host-libgcc", "host-libstdcxx", "host-zlib"}
NIX32 = "0123456789abcdfghijklmnpqrsvwxyz"


def pins():
    data = json.loads(PINS.read_bytes())
    if not isinstance(data, dict) or set(data) != KEYS:
        raise ValueError("unexpected toolchain inputs")
    for item in data.values():
        if (not isinstance(item, dict) or set(item) != {"path", "nar"}
                or not all(isinstance(s, str) for s in item.values())
                or not re.fullmatch(rf"/nix/store/[{NIX32}]{{32}}-[-.a-zA-Z0-9_+]+", item["path"])
                or not re.fullmatch(rf"sha256:[01][{NIX32}]{{51}}", item["nar"])):
            raise ValueError("malformed toolchain pin")
    return data


def locate(filename, dirs, fetch, scratch, *, size=None):
    for directory in dirs:
        path = directory / filename
        if os.path.lexists(path):
            check_file(path, size)
            return path
    if not fetch:
        raise ValueError(f"missing {filename}, use --fetch to obtain missing files")
    dest = scratch / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    sp.run(["curl", "-q", "--fail", "--show-error", "--silent", "--max-time", "180",
            "--max-filesize", str(size or 65536), "--retry", "2", "--output", dest,
            "https://cache.nixos.org/" + filename], check=True, timeout=600)
    check_file(dest, size)
    return dest


def check_file(path, size):
    info = path.lstat()
    valid_size = 0 < info.st_size <= 65536 if size is None else info.st_size == size
    if not stat.S_ISREG(info.st_mode) or not valid_size:
        raise ValueError(f"bad cache input: {path}")


def unpack(key, pin, cli, inputs, fetch, work):
    path = pin["path"]
    filename = Path(path).name.split("-", 1)[0] + ".narinfo"
    downloads = work / "incoming"
    sources = [inputs / "metadata", image.downloaded_metadata(), image.nit / "tests/fixtures/ripgrep"]
    metadata = locate(filename, sources, fetch, downloads)
    auth = ["--path", path, "--metadata", metadata]
    # Derive the archive URL from the local pin. FileSize is a bounded
    # transport hint, distinct from the signed size of the decoded NAR.
    fields = image.run(cli, "cache", "info", *auth).rstrip("\n").split("\t")
    url = f"nar/{pin['nar'][7:]}.nar.zst"
    if (len(fields) != 7 or fields[:2] != [path, pin["nar"]] or fields[3:5] != ["zstd", url]
            or not fields[6].isdigit() or not 1 <= int(fields[6]) <= 256 << 20):
        raise ValueError(f"incorrect authenticated cache record: {key}")
    local = Path(os.environ.get("ARCHIVES", image.nit / "target/archives"))
    archive = locate(url, [inputs, local], fetch, downloads, size=int(fields[6]))
    result = work / key
    sp.run([cli, "cache", "unpack", *auth, "--archive", archive, "--output", result],
           check=True, timeout=180)
    obj = result / "object"
    if not stat.S_ISDIR(obj.lstat().st_mode):
        raise ValueError(f"toolchain object must be a directory: {key}")
    for source, target in ((metadata, inputs / "metadata" / filename), (archive, inputs / url)):
        if source.is_relative_to(downloads):
            cache.private(inputs)
            cache.private(target.parent)
            cache.publish(source, target)
    print(f"Verified {key} ({fields[2]} NAR bytes)", flush=True)
    return obj


def component(tree, name, directory=False):
    """Select a known member by name, never through an absolute store link."""
    path = tree
    if Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError(f"invalid toolchain member: {name}")
    for part in Path(name).parts:
        path = path / part
        mode = path.lstat().st_mode
        if path == tree / name and not directory:
            if not stat.S_ISREG(mode):
                raise ValueError(f"expected regular toolchain member: {name}")
        elif not stat.S_ISDIR(mode):
            raise ValueError(f"expected real toolchain directory: {name}")
    return path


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
