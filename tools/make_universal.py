"""Pack compiled services and declared packages for two Linux 7.4.0 architectures."""
from contextlib import ExitStack
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace
import tempfile
import zipfile

import arm64
import arm64_runtime as arm
import image
import local_index
from make_demo import write
import personal
import universal_guest as guest
import vm_diff
import vm_pack


def encode(generations, candidate, *, lab=False, user=False, home=None, profile=None, consoles=None,
           check_guest=None):
    if consoles is not None and (profile is None or not isinstance(consoles, dict)
                                 or set(consoles) != set(guest.TARGETS)):
        raise ValueError("the two startup scripts require a matching personal profile")
    if profile is not None and (not isinstance(profile, dict) or set(profile) != set(guest.TARGETS) or home is None):
        raise ValueError("the profile archive requires a pair of home and package layers")
    if set(generations) != set(guest.TARGETS) or (home is not None and (
            not isinstance(home, dict) or set(home) != set(guest.TARGETS) or not user or lab)):
        raise ValueError("the two generations and optional user home layers must match the target platforms")
    tools = Path(__file__).resolve().parent
    scripts = {name: tools / ("universal_guest.py" if name == "__main__.py" else name)
               for name in guest.PROGRAMS}
    home_meta = None
    if home is not None:
        scripts.update({name: tools / name for name in guest.HOME_PROGRAMS})
        home_meta = {target: (home[target] / "manifest.json").read_bytes() for target in guest.TARGETS}
    profile_meta = None
    if profile is not None:
        profile_meta = {target: (profile[target] / "manifest.json").read_bytes() for target in guest.TARGETS}
    sources = {name: path.read_bytes() for name, path in scripts.items()}
    manifests = {target: (folder / "generation.json").read_bytes() for target, folder in generations.items()}
    scripts_by_target = None
    if consoles is not None:
        scripts_by_target = {}
        for target, path in consoles.items():
            with personal.directory(path.parent) as parent:
                scripts_by_target[target] = personal.read(parent, path.name, guest.START_LIMITS[f"{target}/boot-console"])
    expected = guest.fingerprint(sources, manifests, lab=lab, user=user, home=home_meta, profile=profile_meta,
                                 consoles=scripts_by_target)
    with candidate.open("xb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(stream, "w") as archive:
            archive.comment = expected
            for name, path in scripts.items():
                write(archive, name, path)
            for target, kernel in guest.TARGETS.items():
                for name in ("generation.json", "nit.lock", kernel, "initrd"):
                    path = generations[target] / name
                    member = f"{target}/{name}"
                    if not 0 < path.lstat().st_size <= guest.LIMITS[member]:
                        raise ValueError(f"unsupported file size for {member}")
                    write(archive, member, path)
                if home is not None:
                    write(archive, f"{target}/home.json", home[target] / "manifest.json")
                    write(archive, f"{target}/home.cpio", home[target] / "home.cpio")
                    if target == arm.TARGET:
                        write(archive, f"{target}/home.Image", home[target] / "Image")
                if profile is not None:
                    write(archive, f"{target}/profile.json", profile[target] / "manifest.json")
                    write(archive, f"{target}/profile.cpio", profile[target] / "profile.cpio")
                if consoles is not None:
                    write(archive, f"{target}/boot-console", consoles[target])
        stream.flush()
        os.fchmod(stream.fileno(), 0o700)
        os.fsync(stream.fileno())
    # Check what a recipient will actually run, without executing the archive.
    for target in guest.TARGETS:
        with ExitStack() as stack:
            seed = None if home is None else SimpleNamespace(number=0, data=None)
            meta, (_, fd), _ = guest.load(candidate, stack, target, expected=expected, store=seed)
            if check_guest is not None:
                check_guest(candidate, target, meta, fd)


def warn_space(target, init, initrd_bytes):
    # The guest uses actual MemTotal and allocated blocks after boot. This
    # estimate cannot account for file rounding, running services or kernel use.
    optional = re.search(rb"^nit_optional_kib=([0-9]+)$", init, re.M)
    if optional:
        estimate = initrd_bytes + int(optional[1]) * 1024 + (16 << 20)
        if estimate > (640 << 20) * 65 // 100:
            print(f"Warning: {target} optional packages may exceed the default guest tmpfs. "
                  "Use --memory 1024, 1536 or 2048 if the host has room.", file=sys.stderr)


def check_image(output, meta, target, requested):
    boot = b"var/lib/nit/profiles/1/nit.lock"
    medium = b"var/lib/nit/.nit-offline/available.lock"
    embedded = {boot: None, medium: None, b"init": None}
    _, files = vm_diff.contents(output, meta, private=True, collect=embedded)
    if (embedded[boot] != (output / "nit.lock").read_bytes() or not embedded[medium]
            or not embedded[b"init"]):
        raise ValueError(f"{target} image lacks the correct embedded package locks")
    revision, index, packages = guest.selection(embedded[boot], target)
    if (guest.selection(embedded[medium], target) != (revision, index, requested)
            or not set(packages) <= set(requested)):
        raise ValueError(f"{target} offline packages differ from the Nith declaration")
    warn_space(target, embedded[b"init"], (output / "initrd").stat().st_size)
    return files


def assemble(entry, work):
    inputs = personal.both_platforms(entry, work, image, local_index)
    _, requested = image.project_requests(inputs[arm.TARGET])
    generations = {}
    etc = None
    for target in guest.TARGETS:
        print(f"Building {target} from local packages", flush=True)
        output = work / target
        if target == arm.TARGET:
            meta = arm64.build(output, config=inputs[target], saved=True, declared_only=True)
        else:
            meta = image.build(inputs[target], output, work / "objects", quiet=True, custom=True, offline=True)
        files = check_image(output, meta, target, requested)
        if etc is not None and files != etc:
            raise ValueError("the two generations disagree on /etc")
        etc = files
        generations[target] = output
    return generations


def build(entry, output, state):
    output = vm_pack.destination(state, output)
    if not os.environ.get("BUSYBOX") or not os.access(image.nit_cli, os.X_OK):
        raise ValueError("prepare the x86-64 BUSYBOX and make nit-offline first")

    def pack(candidate):
        with tempfile.TemporaryDirectory(prefix="nixith-universal-") as directory:
            encode(assemble(entry, Path(directory)), candidate)

    checksum = vm_pack.archive(state, output, pack)
    print("Both VM images include your /etc and compiled service arguments. Review them before sharing.")
    print(f"{checksum}  {output}")
