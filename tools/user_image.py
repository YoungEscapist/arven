#!/usr/bin/env python3
"""Build a native ARM64 user session from the shared, pinned Nith profile."""
import argparse
import mmap
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile

import arm64
import arm64_runtime as arm
import image
import universal_guest as guest
import vm_diff


X86 = "x86_64-linux"
SYSTEM = {"hostname": "nixith-user", "init": "ninit", "desktop": "console"}


def project(work):
    folder = work / "public"
    (folder / "etc").mkdir(parents=True)
    public = image.source / "configs/console"
    for name in ("os-release", "passwd", "group", "hosts"):
        source = public / "etc" / name
        if not stat.S_ISREG(source.lstat().st_mode):
            raise ValueError(f"invalid public etc input: {name}")
        shutil.copyfile(source, folder / "etc" / name)
    # The original x86 profile selects every entry of apps.lock. Express
    # exactly this selection explicitly for the Nith retarget command.
    before = guest.selection((public / "apps.lock").read_bytes(), X86)
    lock = (image.source / "configs/arm64/catalog.lock").read_bytes()
    if before[2] != ["hello", "ripgrep"] or guest.selection(lock, arm.TARGET) != before:
        raise ValueError("the two signed user selections must agree")
    (folder / "catalog.lock").write_bytes(lock)
    header = b'packages "apps.lock" "x86_64-linux"'
    text = (public / "user.nith").read_bytes()
    if text.splitlines().count(header) != 1 or text.count(header) != 1:
        raise ValueError("unexpected bundled user package declaration")
    expanded = text.replace(header, b'packages "catalog.lock" "x86_64-linux" [hello, ripgrep]')
    source = folder / "user.nith"
    source.write_bytes(expanded)
    source.write_bytes(sp.check_output([image.nith, "retarget", source, arm.TARGET], timeout=30))
    if sp.check_output([image.nith, "retarget", source, X86], timeout=30) != expanded:
        raise ValueError("retarget changed more than the platform in the Nith user profile")
    return source


def assemble(work, result, tools, programs):
    kernel = tools / "kernel/Image"
    arm.kernel_check(kernel)
    entry = project(work)
    export = work / "config"
    image.run(image.nith, "system", entry, export)
    config, commands = image.settings(export)
    lock = export / "nit.lock"
    if config != SYSTEM or lock.read_bytes() != (entry.parent / "catalog.lock").read_bytes():
        raise ValueError("unexpected ARM64 user console or package selection")
    image.install(lock, work / "packages", target=arm.TARGET)
    image.include_catalogue(work / "packages", lock, target=arm.TARGET)
    arm64.bootstrap(work, tools, programs, live=False, user=True)
    image.service_project(entry, export, work, config, target=arm.TARGET, custom=True)
    image.check_commands(work, commands)
    image.finish_init(work, live=False)
    return arm64.write_generation(work, result, kernel, lock, config, saved=True, user=True)


def build(output, tools, programs):
    if os.path.lexists(output):
        raise ValueError(f"choose a new generation directory: {output}")
    output.parent.mkdir(exist_ok=True, parents=True)
    mask = os.umask(0o022)
    try:
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            work = Path(tmp).absolute()
            meta = assemble(work, work / "generation", tools, programs)
            image.publish(work / "generation", output)
    finally:
        os.umask(mask)
    print(f"{output}: Linux {meta['kernel']} {meta['target']} UID 1000 initrd {meta['sha256']['initrd']}")


def verify_public(folder, target, entry, work):
    """Match the guest's examples and scripts to the public repository templates."""
    is_arm = target == arm.TARGET
    info = arm.validate(folder, saved=True, user=True) if is_arm else image.validate(folder)
    if info.get("console_uid") != 1000 or info["system"] != SYSTEM or info["kernel"] != arm.VERSION:
        raise ValueError(f"expected a Linux 7.4.0 user session for {target}")
    output = work / target
    image.run(image.nith, "system", entry, output)
    lock = (output / "nit.lock").read_bytes()
    if lock != (folder / "nit.lock").read_bytes():
        raise ValueError("the user session no longer matches the public package lock")
    source = b"etc/nixith/source/"
    expected = {
        source + b"system.nith": entry.read_bytes().replace(b'packages "apps.lock"', b'packages "nit.lock"'),
        source + b"nit.lock": lock,
        b"profiles/1/nit.lock": lock,
        b"etc/nixith/init": b"ninit\n",
        b"init": (image.source / "boot/init").read_bytes() + (image.source / "boot/start").read_bytes(),
        b"bin/final": (image.source / "boot/final").read_bytes(),
    }
    if is_arm:
        expected[source + b"catalog.lock"] = lock
    for name in ("dispatch", "plan"):
        expected[b"etc/nixith/services/" + name.encode()] = (output / "services" / name).read_bytes()
    for name in ("os-release", "passwd", "group", "hosts", "hostname"):
        path = b"etc/" + name.encode()
        expected[path] = (output / "etc" / name).read_bytes()
        if name != "hostname":
            expected[source + path] = expected[path]
    for name in ("services.nith", "greeting.nith"):
        expected[b"etc/nixith/user/" + name.encode()] = (image.source / "configs/user" / name).read_bytes()
    for script in (image.source / "boot/user").iterdir():
        body = script.read_bytes()
        if is_arm and script.name in ("console", "prepare-user"):
            body = body.replace(b"/dev/ttyS0", b"/dev/ttyAMA0")
        expected[b"bin/" + os.fsencode(script.name)] = body
    collected = dict.fromkeys(expected)
    vm_diff.contents(folder, info, collect=collected)
    collected[b"bin/interactive"] = image.user_interactive(collected[b"bin/interactive"], expected[b"bin/interactive"])
    if collected != expected:
        raise ValueError(f"changed public guest inputs for {target}")
    with (folder / "initrd").open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        offset = 0
        for _ in image.parts:
            for name, mode, _, end in vm_diff.records(data, offset):
                if name is None:
                    offset = end
                    break
                if stat.S_ISDIR(mode) or name in expected:
                    continue
                if (name.startswith((b"etc/nixith/", b"home/", b"root/"))
                        or name in (b"bin/nixith", b"lib/nixith/export-drivers")):
                    raise ValueError(f"unexpected user session file: {name!r}")


def pack(output, x86, native, *, clients=None, tools=None, profile=None, selection=None, state=None,
         candidates=None, check_guest=None):
    import make_demo
    import make_universal
    import vm_pack

    original = image.source
    state = original / "build/vm-state" if state is None else state
    if (selection is not None or candidates is not None) and (profile is None or clients is None):
        raise ValueError("extra packages require a complete personal profile")
    output = vm_pack.destination(state, output)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp).absolute()
        fixed = work / "templates"
        make_demo.templates(fixed, native_arm=True, user=True)
        try:
            image.source = fixed
            verify_public(x86, X86, fixed / "configs/console/user.nith", work)
            verify_public(native, arm.TARGET, project(work), work)
        finally:
            image.source = original
        folders = {X86: x86, arm.TARGET: native}
        if selection is not None:
            import user_rebase
            for target, folder in folders.items():
                lock = selection.boot[target]
                if (folder / "nit.lock").read_bytes() != lock.read_bytes():
                    private = work / ("base-" + target)
                    private.mkdir(mode=0o700)
                    folders[target] = user_rebase.rebase(private, folder, lock, target)
        home = None
        if clients is not None:
            import make_home
            home = {}
            # Only the two client binaries and the committed boot templates
            # enter these layers. Never take a seed, input directory or draft.
            for target, client in zip(guest.TARGETS, clients, strict=True):
                layer = work / ("home-" + target)
                layer.mkdir()
                home[target] = make_home.stage(layer, folders[target], client, target, tools, boot=fixed / "boot")
        personal = None
        consoles = None
        if profile is not None:
            import make_user_profile
            import profile_start
            import user_pool
            names = selection.names if selection is not None else user_pool.PROGRAMS
            personal = {}
            consoles = {}
            x86_bin, arm_bin, x86_nit, arm_nit = profile
            for target, binaries, nit in ((X86, x86_bin, x86_nit), (arm.TARGET, arm_bin, arm_nit)):
                layer = work / ("profile-" + target)
                layer.mkdir()
                consoles[target] = layer / "boot-console"
                consoles[target].write_bytes(profile_start.console(target, source=fixed))
                personal[target] = make_user_profile.stage(
                    layer, folders[target], binaries, nit, target, x86_bin / "nith", source=fixed, names=names,
                    candidates=candidates)
        checksum = vm_pack.archive(state, output, lambda path: make_universal.encode(
            folders, path, user=True, home=home, profile=personal, consoles=consoles, check_guest=check_guest))
    print(f"{checksum}  {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pack", nargs=2, type=Path, metavar=("X86_DIR", "ARM_DIR"),
                        help="package the two existing user sessions in a new .pyz")
    parser.add_argument("--home-clients", nargs=2, type=Path, metavar=("X86_HOME", "ARM_HOME"),
                        help="include the optional home transport in a new user archive")
    parser.add_argument("--profile", nargs=4, type=Path, metavar=("X86_BIN", "ARM_BIN", "X86_NIT", "ARM_NIT"),
                        help="include native personal profile tools and the five signed programs")
    parser.add_argument("--tools", type=Path, default=image.source / "build/arm-toolchain")
    parser.add_argument("--programs", type=Path, default=image.source / "build/arm-user-bin")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    if args.profile and not args.home_clients:
        parser.error("--profile requires --home-clients")
    if args.home_clients and not args.pack:
        parser.error("--home-clients requires --pack")
    try:
        if args.pack:
            os.umask(0o022)
            pack(args.output, *args.pack, clients=args.home_clients, tools=args.tools, profile=args.profile)
        else:
            build(args.output, args.tools, args.programs)
    except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(f"user-image: {error}")
