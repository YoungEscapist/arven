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
START_PROFILE = b"nixith-user-profile-2 "
PROFILES = (PROFILE, START_PROFILE)
HOME_PROGRAMS = ("home_vm.py", "home_store.py", "home_wire.py", "personal.py")
HOME_LIMITS = {**LIMITS, **dict.fromkeys(HOME_PROGRAMS, 65536), f"{arm.TARGET}/home.Image": arm.LIMITS["Image"]}
for platform in TARGETS:
    HOME_LIMITS[f"{platform}/home.json"] = 2048
    HOME_LIMITS[f"{platform}/home.cpio"] = 16 << 20


PROFILE_LIMITS = dict(HOME_LIMITS)
for platform in TARGETS:
    PROFILE_LIMITS[f"{platform}/profile.json"] = 2048
    PROFILE_LIMITS[f"{platform}/profile.cpio"] = 64 << 20
START_LIMITS = {**PROFILE_LIMITS, **{f"{target}/boot-console": 16384 for target in TARGETS}}


def check_console(target, data):
    """Reject mixed or incomplete guest templates before calculating their checksum."""
    tty, other = b"/dev/ttyS0", b"/dev/ttyAMA0"
    if target == arm.TARGET:
        tty, other = other, tty
    if (not 0 < len(data) <= START_LIMITS[f"{target}/boot-console"] or b"\0" in data or b"\r" in data
            or not data.startswith(b"#!/bin/sh\n") or not data.endswith(b"\nexec /bin/sh -i\n")
            or data.count(tty) != 2 or other in data or data.count(b"/bin/nixith apply") != 1):
        raise ValueError("invalid personal startup console")
    # These are format checks, not a way to authenticate shell code. Trust
    # requires verifying the complete archive before executing the launcher.
    for marker in (b"State: started", b"export NIT_OFFLINE_ROOT=/run/user/1000/nit\n",
                   b'if test "$(id -u)" = 1000 &&', b"test ! -e /etc/nixith/home.seed &&",
                   b"busybox mkdir -m 700 /run/user/1000/nixith/boot-attempt &&",
                   b"busybox cmp -s /etc/nixith/user/profile.nith /home/demo/profile.nith &&",
                   b"/bin/nixith apply </dev/null; then\n", b"NIXITH-PROFILE-APPLIED",
                   b"NIXITH-PROFILE-FAILED", b"NIXITH-TTY"):
        _, found, data = data.partition(marker)
        if not found:
            raise ValueError("incomplete personal startup console")


def fingerprint(sources, manifests, *, lab=False, user=False, home=None, profile=None, consoles=None):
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
    if consoles is not None:
        if profile is None or set(consoles) != set(TARGETS):
            raise ValueError("two startup consoles require a personal profile")
        for target in TARGETS:
            data = consoles[target]
            check_console(target, data)
            digest.update(hashlib.sha256(data).digest())
        prefix = START_PROFILE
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
    return _inspect(archive, expected)[0]


def _inspect(archive, expected):
    """Return the manifests and the exact console bytes covered by the fingerprint."""
    entries = archive.infolist()
    with_boot = archive.comment.startswith(START_PROFILE)
    with_profile = archive.comment.startswith(PROFILES)
    with_home = with_profile or archive.comment.startswith(HOME)
    if with_profile:
        limits = START_LIMITS if with_boot else PROFILE_LIMITS
    else:
        limits = HOME_LIMITS if with_home else LIMITS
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
    consoles = {target: archive.read(f"{target}/boot-console") for target in TARGETS} if with_boot else None
    key = fingerprint(scripts, manifests, lab=lab, user=user, home=home, profile=profile, consoles=consoles)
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
    return result, consoles


def load(file, stack, target, *, expected=None, store=None, draft=None, activate=False):
    """Only materialize the selected architecture. Keep RAM bounded during --check."""
    if target not in TARGETS:
        raise ValueError("unknown platform")
    with zipfile.ZipFile(file) as archive:
        metadata, consoles = _inspect(archive, expected)
        meta = metadata[target]
        lab = archive.comment.startswith(LAB)
        with_profile = archive.comment.startswith(PROFILES)
        user = with_profile or archive.comment.startswith((USER, HOME))
        if (activate or draft is not None) and not with_profile:
            raise ValueError("a draft requires a personal profile")
        review = None
        if with_profile:
            import home_vm
            review = home_vm.check_session(True, store, draft, activate)
        if store is not None and not (with_profile or archive.comment.startswith(HOME)):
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
                console = consoles[target] if activate and consoles is not None else None
                if review is not None:
                    review.verify(store, draft)
                home_vm.write_draft(stream, draft, boot_target=target if activate else None, console=console,
                                    reviewed=review is not None)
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
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--system", choices=TARGETS, help="default to the host CPU architecture")
    parser.add_argument("--memory", type=int, choices=(640, 1024, 1536, 2048), metavar="MiB",
                        help="guest RAM in MiB, 640 by default, or 1024, 1536, 2048 for large optional packages")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="verify both images, or the selected one, without QEMU")
    action.add_argument("--tcg", action="store_true", help="force CPU emulation")
    with zipfile.ZipFile(sys.argv[0]) as archive:
        expected = archive.comment
    with_profile = expected.startswith(PROFILES)
    with_home = with_profile or expected.startswith(HOME)
    if with_home:
        from personal import Once
    if with_profile:
        action.add_argument("--save-config", metavar="NEW.nith",
                            help="copy only profile.nith from --home to a new file without booting")
        inputs = parser.add_mutually_exclusive_group()
        inputs.add_argument("--config", metavar="FILE", help="copy one .nith draft into a new session")
        if expected.startswith(START_PROFILE):
            inputs.add_argument("--resume-profile", action=Once, metavar="FILE.nith",
                                help="apply a reviewed file matching profile.nith in a trusted --home STORE --restore N")
            inputs.add_argument("--boot-profile", action=Once, metavar="FILE.nith",
                                help="apply this trusted personal profile as demo in a fresh guest before the prompt")
    if with_home:
        parser.add_argument("--home", action=Once, metavar="STORE", help="restore a private demo home and enable home save")
        parser.add_argument("--restore", action=Once, type=int, metavar="N", help="choose an earlier --home generation")
        action.add_argument("--history", action="store_true", help="verify the saved versions without booting")
    options = parser.parse_args()
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11):
        parser.error("Linux and Python 3.11 or newer are required")
    if not os.getuid() or not os.geteuid():
        parser.error("use a regular user")
    if options.check and options.memory:
        parser.error("--memory requires a boot")
    if getattr(options, "resume_profile", None) is not None and (
            not options.home or not options.restore or options.restore < 1 or options.history or options.check
            or options.save_config is not None):
        parser.error("--resume-profile requires --home STORE --restore N and a boot")
    if getattr(options, "boot_profile", None) is not None and (
            options.home is not None or options.restore is not None or options.history or options.check
            or options.save_config is not None):
        parser.error("--boot-profile requires an isolated fresh boot without --home")
    if with_profile and options.config is not None and (options.history or options.check or options.restore is not None):
        parser.error("--config requires a new session, review your draft with nixith plan")
    with ExitStack() as session:
        store = None
        draft = None
        activate = False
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
            draft, activate = home_vm.session_draft(options, store)
        if options.check:
            if with_home and store is None:
                store = SimpleNamespace(number=0, data=None)
            for target in ([options.system] if options.system else TARGETS):
                with ExitStack() as stack:
                    meta, _, _ = load(sys.argv[0], stack, target, expected=expected, store=store)
                    extra = " + home + profile" if with_profile else " + home" if with_home else ""
                    print(f"Verified {target}  Linux {meta['kernel']}  ninit  {meta['system']['hostname']}{extra}")
            return 0
        return launch(options, parser, expected, store, draft, activate=activate)


def launch(options, parser, expected, store, draft, *, activate=False):
    target = options.system or os.uname().machine + "-linux"
    if target not in TARGETS:
        parser.error("choose --system x86_64-linux or --system aarch64-linux")
    with ExitStack() as stack:
        meta, descriptors, files = load(sys.argv[0], stack, target, expected=expected, store=store, draft=draft,
                                        activate=activate)
        module = arm if target == arm.TARGET else x86
        command = module.qemu(*files, interactive=True, software=options.tcg, memory_mib=options.memory or 640)
        if not shutil.which(command[0]):
            parser.error(f"QEMU for {target} unavailable: {command[0]}")
        print(f"NixithOS Next · Linux {meta['kernel']} · ninit · {target} · {meta['system']['hostname']}")
        account = "demo (UID 1000)" if meta.get("console_uid") == 1000 else "root"
        print(f"Тестовая ВМ без сети и диска. Консоль {account} без пароля.")
        if expected.startswith(PROFILES):
            print("Личный профиль пакетов и служб · /home/demo/profile.nith")
            if activate:
                print("Личный профиль будет применён в памяти ВМ от имени demo при входе.")
            elif draft is not None:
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
