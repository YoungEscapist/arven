#!/usr/bin/env python3
"""Build a self-contained, editable two-architecture lab from the public console examples."""
import argparse
import mmap
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile

import arm64
import arm64_runtime as arm
import image
from launcher import local_tools, root
import local_index
from make_demo import templates
import make_universal
import name_snapshot
import personal
import universal_guest as guest
import vm_diff
import vm_pack


X86 = "x86_64-linux"
PROGRAMS = sorted(local_index.BASE)
PROJECT = b"etc/nixith/source/"
MEDIUM = b"var/lib/nit/.nit-offline/"


def arm_project(public, folder):
    """Retarget the same two public examples and select exactly the shared offline pool."""
    folder.mkdir()
    (folder / "etc").mkdir()
    for name in personal.ETC:
        (folder / "etc" / name).write_bytes((public / "etc" / name).read_bytes())
    for name in ("system.nith", "report.nith"):
        text = sp.check_output([image.request_cli(), "retarget", public / name, arm.TARGET], timeout=30)
        (folder / name).write_bytes(text)
        back = sp.check_output([image.request_cli(), "retarget", folder / name, X86], timeout=30)
        if back != (public / name).read_bytes():
            raise ValueError(f"unrelated changes while retargeting {name}")
    files = image.catalogue(public / "catalog.lock")
    (folder / "catalog.lock").write_bytes(local_index.lock_for(image.nit_cli, files, PROGRAMS, target=arm.TARGET))


def check_payload(folder, target, project, names):
    """Reject extra project files, mismatched templates, optional inputs and export channels."""
    lock = (folder / "nit.lock").read_bytes()
    revision, key, required = guest.selection(lock, target)
    if required != ["ripgrep"]:
        raise ValueError("the editable lab must start with only ripgrep")
    expected = {PROJECT + b"nit.lock": lock,
                MEDIUM + b"nixpkgs.names": names,
                b"var/lib/nit/profiles/1/nit.lock": lock}
    for path in ("system.nith", "report.nith", "catalog.lock", *("etc/" + s for s in personal.ETC)):
        expected[PROJECT + path.encode("ascii")] = (project / path).read_bytes()
    selected = None
    with (folder / "initrd").open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        offset = 0
        for _ in image.parts:
            for name, mode, start, end in vm_diff.records(data, offset):
                if name is None:
                    offset = end
                    break
                if name in (b"lib/nixith/export-drivers", b"bin/nixith-export"):
                    raise ValueError("unexpected lab export channel")
                if name in (PROJECT[:-1], PROJECT + b"etc") and stat.S_ISDIR(mode):
                    continue
                if name == MEDIUM + b"available.lock":
                    if selected is not None or not stat.S_ISREG(mode) or not 0 < end - start <= 1 << 20:
                        raise ValueError("invalid lab medium lock")
                    selected = guest.selection(data[start:end], target)
                elif name in expected:
                    content = expected.pop(name)
                    if not stat.S_ISREG(mode) or end - start != len(content) or data[start:end] != content:
                        raise ValueError(f"unexpected lab data in {name!r}")
                elif name.startswith(PROJECT) or name in (PROJECT[:-1], MEDIUM + b"nixpkgs.names",
                                                         b"var/lib/nit/profiles/1/nit.lock"):
                    raise ValueError(f"unexpected or duplicate lab input {name!r}")
        if expected or offset != len(data) or selected != (revision, key, PROGRAMS):
            raise ValueError("incomplete or inconsistent lab image")


def assemble(work):
    fixed = work / "public"
    templates(fixed, native_arm=True)
    public = fixed / "configs/console"
    project = work / "project"
    names = name_snapshot.verified(local_index.names_path(image))
    tools = Path(os.environ.get("NIXITH_ARM_TOOLS", root / "build/arm-toolchain")).absolute()
    clients = Path(os.environ.get("NIXITH_ARM_PROGRAMS", root / "build/arm-live")).absolute()
    generations = {target: work / target for target in guest.TARGETS}
    original = image.source
    try:
        # Only the repository's committed examples are eligible. No path to
        # a personal project or existing generation is accepted by this tool.
        image.source = fixed
        arm_project(public, project)
        image.build(public / "system.nith", generations[X86], work / "objects",
                    quiet=True, live=True, offline=True, with_names=True)
        check_payload(generations[X86], X86, public, names)
        build = work / "arm-build"
        build.mkdir()
        arm64.assemble(build, generations[arm.TARGET], tools, clients, project=project / "system.nith",
                       with_names=True, example=project / "report.nith")
        check_payload(generations[arm.TARGET], arm.TARGET, project, names)
    finally:
        image.source = original
    return generations


def build(output):
    local_tools()
    if any(v in os.environ for v in local_index.OVERRIDES):
        raise ValueError("the lab uses the standard signed catalogue")
    if not os.environ.get("BUSYBOX"):
        raise ValueError("set BUSYBOX to the trusted static x86-64 binary")
    os.environ.setdefault("NIT_METADATA_CACHE", str(root / "build/narinfo"))
    os.environ.setdefault("NITH_HOST", str(root / "build/nith-host"))
    os.environ["NIXITH_CLIENT"] = str(root / "build/nixith-system")
    image.nit_cli = Path(os.environ.get("NIT_OFFLINE", image.nit / "target/offline/release/nit"))
    for path in (image.nit_cli, image.request_cli(), os.environ["NIXITH_CLIENT"]):
        if not os.access(path, os.X_OK):
            raise ValueError(f"missing client {path}, prepare with make nit-offline system-client")
    state = root / "build/vm-state"
    output = vm_pack.destination(state, output)

    def pack(candidate):
        with tempfile.TemporaryDirectory(prefix="nixith-lab-") as tmp:
            generations = assemble(Path(tmp))
            make_universal.encode(generations, candidate, lab=True)

    digest = vm_pack.archive(state, output, pack)
    print(f"{digest}  {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="a new .pyz filename in an existing directory")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    try:
        build(args.output)
    except (ValueError, RuntimeError, OSError, sp.SubprocessError) as error:
        sys.exit(f"make-lab: {error}")
