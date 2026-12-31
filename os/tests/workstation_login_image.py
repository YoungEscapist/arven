#!/usr/bin/env python3
"""Check both ramdisks without launching any program from the supplied image."""
from contextlib import ExitStack
from pathlib import Path
import argparse
import mmap
import os
import stat
import tempfile

import workstation_login as login
import workstation_access_image as media
import console_runtime as console
from workstation_access_image import content, require, sha


def check(directory, tools, variant, ninit):
    login.verify_tools(tools)
    with ExitStack() as stack:
        disk, details = console.verified(directory, stack, "install")
        raw, hashes, _ = console.parse_manifest((directory / "manifest.json").read_bytes(), "install")
        require(raw.get("edition") == "workstation" and raw["version"] == "7.4.0", "wrong lab image")
        meta = raw["kernshuffle"]
        require(meta["kernel"] == hashes["kernel"], "unexpected kernel")
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="login-elf-")))
        with mmap.mmap(disk, 0, access=mmap.ACCESS_READ) as image:
            blob = media.installer_ramfs(image, hashes["initrd"])
        with media.decompress(blob) as outer:
            files = media.inventory(outer)
            media.check_init(outer, files)
            media.release_login(outer, files)
            setup = media.runtime_digest(work, login.ROOT/"build/workstation-setup", "setup-lib")
            require(sha(content(outer, files, b"bin/console-setup", stat.S_IFREG | 0o755)) == setup,
                    "test setup in the installer")
            esp = content(outer, files, media.ESP, stat.S_IFREG | 0o644)
            require(sha(esp) == details["esp"]["sha256"], "wrong ESP")
            offset, length = meta["initrd_offset"], meta["initrd_bytes"]
            blob = esp[offset:offset+length]
            require(len(blob) == length and sha(blob) == details["system_template"]["initrd"],
                    "wrong system ramdisk")
        print("PASS original installer, no PAM, EFI and kernel checked")
        with media.decompress(blob) as inner:
            files = media.inventory(inner)
            media.check_init(inner, files)
            try:
                media.release_login(inner, files)
            except ValueError as error:
                require("unexpected test PAM login" in str(error), "wrong release check")
            else:
                raise ValueError("normal release accepted the test module")
            for name, program in (("ninit", ninit), ("nixith", login.ROOT / "build/console-nixith"),
                                  ("console-setup", tools / (login.PROGRAM+"-"+variant))):
                runtime = "setup-lib" if name == "console-setup" else "installed"
                data = content(inner, files, ("bin/"+name).encode(), stat.S_IFREG | 0o755)
                require(sha(data) == media.runtime_digest(work, program, runtime), f"wrong {name}")
            policy = login.CONFIG + (login.BLOCK if variant == "deny" else "")
            unit = {f"{login.FOLDER}/{name}".encode(): data.encode() for name, data in
                    (("nx-login", policy), ("other", login.OTHER))}
            modules = {f"{login.RUNTIME}/{name}".encode(): (tools / name).read_bytes()
                       for name in (login.PROVIDER, login.DENY)}
            libpam = b"lib/setup-lib/libpam.so.0"
            actual = {name for name, (mode, _, _) in files.items() if not stat.S_ISDIR(mode)
                      and (b"pam" in name.rsplit(b"/", 1)[-1] or name.startswith(b"etc/nixith/pam-login/"))}
            expected = unit.keys() | modules.keys() | {libpam}
            require(actual == expected, f"unexpected PAM files: {actual ^ expected!r}")
            for mapping, mode in ((unit, 0o444), (modules, 0o555)):
                for name, payload in mapping.items():
                    require(content(inner, files, name, stat.S_IFREG | mode) == payload, f"bad {name!r}")
            for soname, original in (("libpam.so.0", login.LIBPAM),
                                     ("libsodium.so.26", login.SODIUM/"libsodium.so.26")):
                copy = work / soname
                copy.write_bytes(original.read_bytes())
                if login.image.run("patchelf", "--print-rpath", copy).strip():
                    login.image.run("patchelf", "--remove-rpath", copy)
                lib = f"{login.RUNTIME}/{soname}".encode()
                require(content(inner, files, lib, stat.S_IFREG | 0o755) == copy.read_bytes(), "library drift")
            print("PASS", variant, "login-only policy, pinned PAM and libsodium, exact module and ninit, no set-ID")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--variant", choices=("normal", "deny"), required=True)
    parser.add_argument("--ninit", type=Path, required=True)
    args = parser.parse_args()
    require(os.getuid() and os.geteuid(), "use an ordinary user")
    check(args.directory, args.tools, args.variant, args.ninit)
