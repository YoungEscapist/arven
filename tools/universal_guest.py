"""Run one Nith project as an x86-64 or ARM64 Linux 7.4.0 console."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
import re
import shutil
import sys
import subprocess as sp
from types import SimpleNamespace
import zipfile
import zlib

import arm64_runtime as arm
import portable
import vm_runtime as x86


TARGETS = {"x86_64-linux": "bzImage", arm.TARGET: "Image"}
PROGRAMS = ("__main__.py", "portable.py", "vm_runtime.py", "arm64_runtime.py")
LIMITS = dict.fromkeys(PROGRAMS, 65536)
for platform, kernel in TARGETS.items():
    for name in (kernel, "generation.json", "initrd", "nit.lock"):
        LIMITS[f"{platform}/{name}"] = (arm.LIMITS if platform == arm.TARGET else portable.LIMITS)[name]


LAB = b"nixith-lab-1 "
USER = b"nixith-user-1 "
HOME = b"nixith-home-1 "
PROFILE = b"nixith-user-profile-1 "
HOME_PROGRAMS = ("home_vm.py", "home_store.py", "home_wire.py", "personal.py")
HOME_LIMITS = {**LIMITS, **dict.fromkeys(HOME_PROGRAMS, 65536), f"{arm.TARGET}/home.Image": arm.LIMITS["Image"]}
for platform in TARGETS:
    HOME_LIMITS[f"{platform}/home.json"] = 2048
    HOME_LIMITS[f"{platform}/home.cpio"] = 16 << 20


PROFILE_LIMITS = dict(HOME_LIMITS)
for platform in TARGETS:
    PROFILE_LIMITS[f"{platform}/profile.json"] = 2048
    PROFILE_LIMITS[f"{platform}/profile.cpio"] = 64 << 20


def fingerprint(sources, manifests, *, lab=False, user=False, home=None, profile=None):
    """Bind the launcher to these two manifests. Trust still requires an external checksum."""
    digest = hashlib.sha256()
    for data in [*(sources[name] for name in PROGRAMS), *(manifests[target] for target in TARGETS)]:
        digest.update(hashlib.sha256(data).digest())
    if (lab and user) or (home is not None and not user) or (profile is not None and home is None):
        raise ValueError("choose one archive profile")
    if home is not None:
        for data in [*(sources[name] for name in HOME_PROGRAMS), *(home[target] for target in TARGETS)]:
            digest.update(hashlib.sha256(data).digest())
    if profile is not None:
        for target in TARGETS:
            digest.update(hashlib.sha256(profile[target]).digest())
        prefix = PROFILE
    else:
        prefix = HOME if home is not None else USER if user else LAB if lab else b"nixith-universal-1 "
    return prefix + digest.hexdigest().encode("ascii")


def selection(data, target):
    lines = data.decode("ascii").splitlines()
    header = lines[0].split("\t") if lines else []
    if (len(header) != 6 or header[:2] != ["nit-lock-v1", "nit-index-v1"]
            or not re.fullmatch("[0-9a-f]{40}", header[2]) or header[3] != target
            or not re.fullmatch("sha256:[01][0-9abcdfghijklmnpqrsvwxyz]{51}", header[4])
            or header[5] != str(len(lines) - 1) or not 1 < len(lines) <= 129):
        raise ValueError(f"invalid package lock for {target}")
    names = []
    for line in lines[1:]:
        fields = line.split("\t")
        if (len(fields) != 3 or not all(field and field.isprintable() for field in fields)
                or not fields[2].startswith("/nix/store/")):
            raise ValueError(f"invalid package record for {target}")
        names.append(fields[0])
    if names != sorted(set(names)):
        raise ValueError(f"invalid package names for {target}")
    return header[2], header[4], names


def inspect(archive, expected=None):
    entries = archive.infolist()
    with_profile = archive.comment.startswith(PROFILE)
    with_home = with_profile or archive.comment.startswith(HOME)
    limits = PROFILE_LIMITS if with_profile else HOME_LIMITS if with_home else LIMITS
    if len(entries) != len(limits) or {i.filename for i in entries} != limits.keys():
        raise ValueError("unexpected universal VM archive contents")
    for item in entries:
        if (not 0 < item.file_size <= limits[item.filename] or item.flag_bits & 1
                or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
            raise ValueError(f"unsupported universal VM entry: {item.filename}")
    scripts = {name: archive.read(name) for name in PROGRAMS}
    manifests = {target: archive.read(f"{target}/generation.json") for target in TARGETS}
    lab = archive.comment.startswith(LAB)
    user = with_home or archive.comment.startswith(USER)
    home = None
    if with_home:
        scripts.update({name: archive.read(name) for name in HOME_PROGRAMS})
        home = {target: archive.read(f"{target}/home.json") for target in TARGETS}
    profile = None
    if with_profile:
        profile = {target: archive.read(f"{target}/profile.json") for target in TARGETS}
    key = fingerprint(scripts, manifests, lab=lab, user=user, home=home, profile=profile)
    if archive.comment != key or expected not in (None, key):
        raise ValueError("universal launcher or generation manifest changed")
    result = {}
    common = None
    for target, raw in manifests.items():
        meta = json.loads(raw)
        if (not isinstance(meta, dict) or meta.get("kernel") != arm.VERSION
                or not isinstance(meta.get("system"), dict)
                or meta["system"].get("init") != "ninit" or meta["system"].get("desktop") != "console"):
            raise ValueError("expected two Linux 7.4.0 ninit consoles")
        lock = archive.read(f"{target}/nit.lock")
        if target == arm.TARGET:
            if (meta.get("format") != (arm.FORMAT if lab else arm.SAVED) or meta.get("target") != target
                    or not isinstance(meta.get("sha256"), dict)):
                raise ValueError("unexpected ARM64 generation format for this archive")
            digest = meta["sha256"].get("nit.lock")
        else:
            if meta.get("format") != "nixith-generation-1":
                raise ValueError("expected an x86-64 generation")
            digest = meta.get("lock")
        if hashlib.sha256(lock).hexdigest() != digest:
            raise ValueError(f"package lock changed for {target}")
        project = (meta["system"], selection(lock, target))
        if lab and (project[0] != {**arm.SYSTEM, "hostname": "nixith"} or project[1][2] != ["ripgrep"]):
            raise ValueError("expected the public Nith lab with only ripgrep selected at boot")
        if user:
            if (meta.get("console_uid") != 1000 or project[0] != {**arm.SYSTEM, "hostname": "nixith-user"}
                    or project[1][2] != ["hello", "ripgrep"]):
                raise ValueError("expected the UID 1000 Nith user profile")
        elif "console_uid" in meta:
            raise ValueError("unexpected user session in a root archive")
        if common is not None and common != project:
            raise ValueError("the two generations disagree on system settings, signed catalogue or package names")
        if with_home:
            import home_vm
            home_vm.check_manifest(home[target], target, meta)
            if with_profile:
                home_vm.check_manifest(profile[target], target, meta, profile=True)
        common = project
        result[target] = meta
    return result


def load(file, stack, target, *, expected=None, store=None, draft=None, activate=False):
    """Only materialize the selected architecture. Keep RAM bounded during --check."""
    if target not in TARGETS:
        raise ValueError("unknown platform")
    with zipfile.ZipFile(file) as archive:
        meta = inspect(archive, expected)[target]
        lab = archive.comment.startswith(LAB)
        with_profile = archive.comment.startswith(PROFILE)
        user = archive.comment.startswith((USER, HOME, PROFILE))
        if activate and (not with_profile or draft is None or store is not None):
            raise ValueError("profile activation requires a host draft without a home seed")
        if draft is not None and (not with_profile or (store is not None and store.number)):
            raise ValueError("use a new personal profile with --config")
        if store is not None and not archive.comment.startswith((HOME, PROFILE)):
            raise ValueError("this archive has no home transport")
        kfd, kernel = portable.memory(archive, f"{target}/{TARGETS[target]}", stack)
        _, lock = portable.memory(archive, f"{target}/nit.lock", stack)

        def verify(initrd):
            if target == arm.TARGET:
                arm.verify(meta, kernel, initrd, lock, saved=not lab, personal=lab, user=user)
            else:
                x86.verify(meta, kernel, initrd, lock)

        def extend(initrd, stream):
            # The base and each selected layer are independently verified.
            # Only the sealed memory file contains a private draft or seed.
            verify(initrd)
            for name in layers:
                manifest = archive.read(f"{target}/{name}.json")
                details = home_vm.check_manifest(manifest, target, meta, profile=name == "profile")
                entry = archive.getinfo(f"{target}/{name}.cpio")
                digest = hashlib.sha256()
                start = stream.tell()
                with archive.open(entry) as layer:
                    while block := layer.read(1 << 20):
                        digest.update(block)
                        stream.write(block)
                if stream.tell() - start != entry.file_size or digest.hexdigest() != details["layer"]:
                    raise ValueError(f"{name} layer checksum mismatch")
            if draft is not None:
                home_vm.write_draft(stream, draft, boot_target=target if activate else None)
            if store is not None:
                home_vm.write_seed(stream, store.number, store.data)

        layers = (["home"] if store is not None else []) + (["profile"] if with_profile else [])
        if layers:
            import home_vm
            ifd, initrd = portable.memory(archive, f"{target}/initrd", stack, extend=extend)
        else:
            ifd, initrd = portable.memory(archive, f"{target}/initrd", stack)
            verify(initrd)
        if store is not None and target == arm.TARGET:
            details = home_vm.check_manifest(archive.read(f"{target}/home.json"), target, meta)
            kfd, kernel = portable.memory(archive, f"{target}/home.Image", stack)
            if arm.sha(kernel) != details["kernel"]:
                raise ValueError("home kernel checksum mismatch")
            arm.kernel_check(kernel)
    return meta, (kfd, ifd), (kernel, initrd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--system", choices=TARGETS, help="default to the host CPU architecture")
    parser.add_argument("--memory", type=int, choices=(640, 1024, 1536, 2048), metavar="MiB",
                        help="guest RAM in MiB, 640 by default, or 1024, 1536, 2048 for large optional packages")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="verify both images, or the selected one, without QEMU")
    action.add_argument("--tcg", action="store_true", help="force CPU emulation")
    with zipfile.ZipFile(sys.argv[0]) as archive:
        expected = archive.comment
    with_profile = expected.startswith(PROFILE)
    with_home = with_profile or expected.startswith(HOME)
    if with_profile:
        action.add_argument("--save-config", metavar="NEW.nith",
                            help="copy only profile.nith from --home to a new file without booting")
        parser.add_argument("--config", metavar="FILE", help="copy one .nith draft into a new session")
    if with_home:
        parser.add_argument("--home", metavar="STORE", help="restore a private demo home and enable home save")
        parser.add_argument("--restore", type=int, metavar="N", help="choose an earlier --home generation")
        action.add_argument("--history", action="store_true", help="verify the saved versions without booting")
    options = parser.parse_args()
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11):
        parser.error("Linux and Python 3.11 or newer are required")
    if not os.getuid() or not os.geteuid():
        parser.error("use a regular user")
    if options.check and options.memory:
        parser.error("--memory requires a boot")
    if with_profile and options.config is not None and (options.history or options.check or options.restore is not None):
        parser.error("--config requires a new session, review your draft with nixith plan")
    with ExitStack() as session:
        store = None
        draft = None
        if with_home:
            import home_vm
            if options.restore is not None and (not options.home or options.restore < 1):
                parser.error("--restore requires --home and a positive generation number")
            if with_profile and options.save_config is not None:
                if not options.home or options.system or options.memory or options.config is not None:
                    parser.error("--save-config requires --home STORE with optional --restore N")
                return home_vm.save_config(options.home, options.restore, options.save_config)
            if options.history:
                if not options.home or options.restore is not None or options.system or options.memory:
                    parser.error("--history requires only --home STORE")
                return home_vm.show_history(options.home)
            if options.home is not None:
                store = session.enter_context(home_vm.home_store.Store(options.home, options.restore))
        if with_profile:
            draft = home_vm.read_draft(options.config, store)
        if options.check:
            if with_home and store is None:
                store = SimpleNamespace(number=0, data=None)
            for target in ([options.system] if options.system else TARGETS):
                with ExitStack() as stack:
                    meta, _, _ = load(sys.argv[0], stack, target, expected=expected, store=store)
                    extra = " + home + profile" if with_profile else " + home" if with_home else ""
                    print(f"Verified {target}  Linux {meta['kernel']}  ninit  {meta['system']['hostname']}{extra}")
            return 0
        return launch(options, parser, expected, store, draft)


def launch(options, parser, expected, store, draft):
    target = options.system or os.uname().machine + "-linux"
    if target not in TARGETS:
        parser.error("choose --system x86_64-linux or --system aarch64-linux")
    with ExitStack() as stack:
        meta, descriptors, files = load(sys.argv[0], stack, target, expected=expected, store=store, draft=draft)
        module = arm if target == arm.TARGET else x86
        command = module.qemu(*files, interactive=True, software=options.tcg, memory_mib=options.memory or 640)
        if not shutil.which(command[0]):
            parser.error(f"QEMU for {target} unavailable: {command[0]}")
        print(f"NixithOS Next · Linux {meta['kernel']} · ninit · {target} · {meta['system']['hostname']}")
        account = "demo (UID 1000)" if meta.get("console_uid") == 1000 else "root"
        print(f"Тестовая ВМ без сети и диска. Консоль {account} без пароля.")
        if expected.startswith(PROFILE):
            print("Личный профиль пакетов и служб · /home/demo/profile.nith")
            if draft is not None:
                print("Черновик скопирован в память. В госте используйте nixith plan и nixith apply.")
        if store is not None:
            import home_vm
            return home_vm.finish(store, target, command, descriptors)
        print("Справка — commands. Выход — off. При выключении изменения пропадут.", flush=True)
        for fd in descriptors:
            os.set_inheritable(fd, True)
        os.execvp(command[0], command)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (sp.SubprocessError, OSError, ValueError, RuntimeError, EOFError, RecursionError, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(f"nixith-universal: {error}")
