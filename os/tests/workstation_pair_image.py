#!/usr/bin/env python3
"""Check the combined PAM fixture against the pinned System r16 or r21, without booting."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess as sp
import tarfile
import tempfile

import workstation_verify_image as reference
from workstation_verify_image import console, fixture, iso, media, content, require, sha
from console_efi import parameters

auth = fixture.auth
ROOT = fixture.ROOT
REFERENCE = ROOT / "docs/results/workstation-7.4"
VARIANTS = ("normal", "login-deny", "verify-deny")


def boot_file(fd, digest, *, partition_offset=0):
    source = f"/proc/self/fd/{fd}"
    if partition_offset:
        source += f"@@{partition_offset}"
    app = sp.check_output(
        ["mcopy", "-i", source, "::/EFI/BOOT/BOOTX64.EFI", "-"],
        env={**os.environ, "LC_ALL": "C", "MTOOLSRC": "/dev/null"},
        pass_fds=(fd,), timeout=90)
    require(app.startswith(b"MZ") and len(app) <= console.MAX_APP and sha(app) == digest,
            "wrong boot application in EFI partition")
    return app


def boot_payload(app, hashes, role):
    name = b"boot/grub/grub.cfg"
    marker = name.ljust(100, b"\0")
    offset = app.find(marker)
    require(offset >= 0 and app.find(marker, offset + 1) == -1, "wrong GRUB memdisk")
    # Use the same command line as the ordinary installer, including the
    # installed disk identifier slot and reviewed kernel identifier.
    script = (
        "terminal_output console\n"
        f"echo NixithOS Next   Linux 7.4.0   {role}\n"
        f"linux (memdisk)/VMLINUX {parameters(role)} kernshuffle.id={hashes['kernel'][:16]}\n"
        "initrd (memdisk)/INITRD\n"
        "boot\n"
    ).encode()
    for name, digest, limit in (("boot/grub/grub.cfg", sha(script), len(script)),
                                ("VMLINUX", hashes["kernel"], 32 << 20),
                                ("INITRD", hashes["initrd"], 96 << 20)):
        item = tarfile.TarInfo.frombuf(app[offset:offset + 512], "ascii", "strict")
        require(item.isreg() and item.name == name and 0 < item.size <= limit,
                f"wrong {role} GRUB entry {name}")
        start = offset + 512
        offset = start + ((item.size + 511) & ~511)
        data = app[start:start + item.size]
        require(len(data) == item.size and sha(data) == digest, f"wrong {role} {name}")
    return data


def release_rejects(data, files, base_only):
    for guard, message in ((lambda: media.inventory(data, base_only=base_only), "authentication lab content"),
                           (lambda: media.release_login(data, files), "unexpected test PAM")):
        try:
            guard()
        except ValueError as error:
            require(message in str(error), f"unexpected release check failure: {error}")
        else:
            raise ValueError(f"the ordinary release check accepted the paired PAM fixture ({message})")


def installed_layers(data):
    """Keep earlier layers byte-exact and check the deterministic final layer."""
    offset = 0
    while offset < len(data):
        begin = offset
        entries = {}
        canonical = True
        for name, mode, start, end in media.vm_diff.records(data, offset):
            if name is None:
                offset = end
                break
            require(name not in entries, f"duplicate initramfs entry: {name!r}")
            header = data[offset:offset + 110]
            canonical &= (int(header[6:14], 16) == len(entries) + 1
                          and int(header[22:38], 16) == 0
                          and int(header[38:46], 16) == (2 if stat.S_ISDIR(mode) else 1)
                          and int(header[46:54], 16) == 0 and int(header[62:94], 16) == 0
                          and int(header[102:110], 16) == 0)
            entries[name] = (mode, sha(data[start:end]))
            offset = (end + 3) & ~3
    require(canonical and list(entries) == sorted(entries), "noncanonical installed initramfs entries")
    with memoryview(data) as view:
        return sha(view[:begin]), entries


def scan(directory, *, stock, brush):
    base_only = media.BASE_SHELL if brush else ()
    with ExitStack() as stack:
        if stock:
            sums = (REFERENCE / ("system-r21.sha256" if brush else "system-r16.sha256")).read_bytes()
            disk, verified = iso.read_image(directory, stack, iso.WORKSTATION, trusted_sums=sums)
            with iso.vm.regular(directory / "BUILD.json") as src:
                raw = src.read(8193)
            require(sha(raw).encode() == sums.splitlines()[1].split()[0], "stock manifest changed")
            raw = json.dumps(json.loads(raw)["workstation"]).encode()
        else:
            require({child.name for child in directory.iterdir()} ==
                    {"manifest.json", console.APP, console.vm.DISK}, "unexpected test media contents")
            disk, verified = console.verified(directory, stack, "install")
            with console.vm.regular(directory / "manifest.json") as src:
                raw = src.read(8193)
        manifest, hashes, details = console.parse_manifest(raw, "install")
        iso.check_edition(manifest, iso.WORKSTATION)
        require(manifest["version"] == "7.4.0" and "kernshuffle" in manifest
                and all(details[key] == verified[key] for key in details),
                "expected verified Workstation Linux 7.4.0 media")
        kernshuffle = manifest["kernshuffle"]
        installer_app = boot_file(disk, hashes[console.APP], partition_offset=console.vm.OFFSET)
        initrd = boot_payload(installer_app, hashes, "install")
        del installer_app
        with media.decompress(initrd) as outer:
            files = media.inventory(outer)
            media.check_init(outer, files)
            media.release_login(outer, files)
            esp = content(outer, files, media.ESP, stat.S_IFREG | 0o644)
            require(len(esp) == 128 << 20 and sha(esp) == details["esp"]["sha256"], "wrong installed ESP")
            _, start, end = files[media.ESP]
            with memoryview(outer) as view:
                digest = hashlib.sha256(view[:start])
                digest.update(view[end:])
            slot = details["esp"]["offset"]
            require(esp[slot - len(b"nixith.id="):slot + 32] ==
                    b"nixith.id=0123456789abcdef0123456789abcdef", "wrong installed EFI identifier")
            position = kernshuffle["initrd_offset"]
            size = kernshuffle["initrd_bytes"]
            template = details["system_template"]
            require(sha(esp[position:position + size]) == template["initrd"],
                    "wrong installed initramfs offset")
            with tempfile.TemporaryFile() as copy:
                copy.write(esp)
                copy.flush()
                app = boot_file(copy.fileno(), template[console.APP])
            del esp
        initrd = boot_payload(app, template, "system")
        del app
        with media.decompress(initrd) as inner:
            reader = media.inventory if stock else media.layer_files
            files = reader(inner, base_only=base_only)
            media.check_init(inner, files)
            if stock:
                media.release_login(inner, files)
            else:
                release_rejects(inner, files, base_only)
            base, files = installed_layers(inner)
            return (hashes["kernel"], digest.hexdigest(), base, files,
                    manifest.get("coreutils"), details["profile"])


def check(args):
    release = "System r21" if args.brush else "System r16"
    auth.verify_tools(args.login_tools, paired=True, brush=args.brush)
    fixture.verify_tools(args.verify_tools, paired=True, brush=args.brush)
    stock_kernel, stock_outer, stock_base, expected, coreutils, profile = scan(args.stock, stock=True, brush=args.brush)
    kernel, outer, base, actual, actual_coreutils, actual_profile = scan(args.directory, stock=False, brush=args.brush)
    require(kernel == stock_kernel, f"test kernel differs from {release}")
    require((outer, actual_coreutils, actual_profile) == (stock_outer, coreutils, profile),
            f"outer installer differs from {release}")
    require(stock_base == base, f"base installed initramfs layers differ from {release}")

    original = fixture.workstation_system.compile_project(
        fixture.BRUSH_BASE if args.brush else fixture.BASE, args.nith, args.ninit, args.engine)
    project = fixture.project(original, args.nith, args.ninit)
    with tempfile.TemporaryDirectory(prefix="pair-image-") as directory:
        work = Path(directory)
        ninit = media.runtime_digest(work, args.ninit, "installed")
        require(expected[b"bin/ninit"] == (stat.S_IFREG | 0o755, ninit), f"local ninit differs from {release}")

        def put(name, data, mode=0o644):
            expected[name.encode()] = (stat.S_IFREG | mode, sha(data))

        for name in ("etc/nixith/console.nith", "etc/nixith/system/workstation.nith"):
            require(expected[name.encode()] == (stat.S_IFREG | 0o644, sha(original.sources["workstation.nith"])),
                    f"stock project differs at {name}")
            put(name, project.sources["workstation.nith"])
        for name, payload in project.units.items():
            path = "etc/nixith/console-units/" + name
            require(expected[path.encode()] == (stat.S_IFREG | 0o644, sha(original.units[name])),
                    f"stock service graph differs at {path}")
            put(path, payload)

        for folder in (auth.FOLDER, fixture.CONFIG, fixture.RUNTIME):
            expected[folder.encode()] = (stat.S_IFDIR | 0o755, sha(b""))
        login_deny = args.variant == "login-deny"
        put(f"{auth.FOLDER}/nx-login", (auth.CONFIG + (auth.BLOCK if login_deny else "")).encode(), 0o444)
        put(f"{auth.FOLDER}/other", auth.OTHER.encode(), 0o444)
        for name in (auth.PROVIDER, auth.DENY):
            put(f"{auth.RUNTIME}/{name}", (args.login_tools / name).read_bytes(), 0o555)
        login_program = args.login_tools / f"{auth.PROGRAM}-{'deny' if login_deny else 'normal'}"
        expected[b"bin/console-setup"] = (stat.S_IFREG | 0o755,
                                          media.runtime_digest(work, login_program, "setup-lib"))
        for name in ("libpam.so.0", "libaudit.so.1", "libcap-ng.so.0"):
            put(f"{auth.RUNTIME}/{name}", fixture.stripped(fixture.SOURCES[name], work / name), 0o755)

        verify_policy = fixture.policy("deny" if args.variant == "verify-deny" else "normal")
        for name, body in verify_policy.items():
            put(f"{fixture.CONFIG}/{name}", body.encode(), 0o444)
        for name, source in fixture.SOURCES.items():
            payload = (args.verify_tools / name).read_bytes() if name in fixture.TOOLS else (
                fixture.stripped(source, work / name))
            put(f"{fixture.RUNTIME}/{name}", payload, 0o555)
        put(f"{fixture.RUNTIME}/{fixture.PROVIDER}", (args.verify_tools / fixture.PROVIDER).read_bytes(), 0o555)
        put(f"bin/{fixture.VERIFIER}", (args.verify_tools / fixture.VERIFIER).read_bytes(), 0o755)
        put(f"libexec/nixith/{fixture.SERVER}", (args.verify_tools / fixture.SERVER).read_bytes(), 0o700)

    reference.same("installed paired fixture", expected, actual)
    print(f"PASS {release} installer and exact KernShuffle Linux 7.4.0")
    print("PASS", args.variant, "exact installed diff and separate login and verification PAM runtimes")
    print("PASS ordinary release checks reject the fixture, no set-ID")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", metavar="TEST_MEDIA", type=Path)
    parser.add_argument("--stock", type=Path, required=True)
    parser.add_argument("--brush", action="store_true", help="use the pinned System r21 reference")
    parser.add_argument("--login-tools", type=Path, required=True)
    parser.add_argument("--verify-tools", type=Path, required=True)
    parser.add_argument("--variant", choices=VARIANTS, required=True)
    parser.add_argument("--ninit", type=Path, required=True)
    parser.add_argument("--engine", type=Path, default=fixture.access_policy.ORACLE)
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    require(os.getuid() and os.geteuid(), "use an ordinary user")
    check(parser.parse_args())
