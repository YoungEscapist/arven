#!/usr/bin/env python3
"""Move checked project receipts between separate offline source-profile guests."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

import vm_source_build as build
import vm_source_components as components
import vm_source_profile as profile
import vm_source_variants as variants
from source_case import ARM, HOST, LAB, ROOT, cli, require
import image

PINNED = "host and guest build locks agree, wrong flags and invalid constraints kept generation 1"
SENT = profile.PHASES[:4] + [
    PINNED,
    "exported inactive and active choices from generation 3, altered project refused",
    "complete",
]
RECEIVED = profile.PHASES[:4] + [
    PINNED,
    "incompatible and damaged receipts refused without publishing or applying",
    "interrupted import recovered, existing project retained, empty generation untouched",
    "restored generation 3 as 2, switched and rolled back, identical export and same worker",
    "complete",
]
KINDS = ("variant", "component")
KEYS = ("first", "second")
MAX = 65536


def reference(meta, system, kind, key):
    """Independent host view from the signed fixtures used to assemble a clean VM."""
    on = key == "second"
    if kind == "variant":
        stem = "c" if on else "hex"
        options = (meta / (stem + ".options.nith")).read_bytes()
        template = stem + ".nith"
        lock = stem + ".lock"
    else:
        options = (meta / "header-options.nith").read_bytes()
        if not on:
            options = options.replace(b"header = true", b"header = false")
        template = "header.nith" if on else "mixed.nith"
        lock = "available.lock" if on else "without-header.lock"
    fields = [
        ("project", f"nixith-source-project-1\t{system}\n".encode("ascii")),
        ("options.nith", options),
        ("profile.nith", (meta / template).read_bytes()),
        ("catalog.lock", (meta / "available.lock").read_bytes()),
        ("nit.lock", (meta / lock).read_bytes()),
        ("index.tsv", (meta / "index.tsv").read_bytes()),
        ("recipe.tsv", (meta / "recipe.tsv").read_bytes()),
    ]
    return (f"nixith-source-export-1\t{system}\n".encode("ascii") +
            b"".join(f"{key}\t{len(value)}\n".encode("ascii") + value for key, value in fields))


def collect(serial, expected):
    lines = [line for line in serial.splitlines() if line.startswith(b"NIT-XFER")]
    require(len(lines) == len(KEYS), "expected exactly two exports")
    payloads = {}
    for key, line in zip(KEYS, lines, strict=True):
        prefix = f"NIT-XFER {key} ".encode("ascii")
        field = line[len(prefix):]
        require(line.startswith(prefix) and 0 < len(field) <= 2 * MAX and len(field) % 2 == 0
                and re.fullmatch(rb"[0-9a-f]+", field), "bad export frame or order")
        payloads[key] = bytes.fromhex(field.decode("ascii"))
        require(payloads[key] == expected[key], "export does not match the seven verified inputs")
    require(payloads["first"] != payloads["second"], "identical receipts for different options")
    return payloads


@contextmanager
def metadata(args):
    # A native and an ARM64 cache can reside in distinct local directories.
    previous = os.environ.get("METADATA")
    try:
        if args.system == ARM.system and args.arm_metadata:
            os.environ["METADATA"] = str(args.arm_metadata)
        yield
    finally:
        if previous is None:
            os.environ.pop("METADATA", None)
        else:
            os.environ["METADATA"] = previous


def machine(work, args, kind):
    work.mkdir(mode=0o700)
    with metadata(args):
        if kind == "variant":
            root = variants.stage(work, args, variants.Pair.expected(work, args.system))
        else:
            args.activate = args.component
            root = components.stage(work, args, components.Header.expected(work, args.system))
    # Prepare the reference in another process, using explicit CLI flags
    # instead of the guest's Nith compiler or current generation.
    meta = root / "etc/nit"
    package, flag = ("xxd-render", "c_array") if kind == "variant" else ("xxd-include", "header")
    command = cli(args.nit, meta, root / "input", args.system, package=package)
    for value, name in enumerate(("off", "on")):
        data = sp.check_output([*command, "--flag", f"{flag}={value}", "--binary", "hello",
                                "--print-build-lock"], timeout=15)
        require(data.startswith(b"nit-build-lock-v1\t") and len(data) <= 256 << 10,
                "unexpected source build lock")
        (meta / f"{name}.build.lock").write_bytes(data)
    shutil.copyfile(LAB / "transfer-check", meta / "transfer-check")
    return root


def boot(work, args, phases):
    archive = work / "transfer.cpio"
    image.cpio(work / "root", archive)
    try:
        serial = build.launch(work, args, archive)
    finally:
        archive.unlink()
    profile.report(serial, phases)
    return serial


def sender(work, args, kind):
    print("Sender", args.system, kind, flush=True)
    root = machine(work, args, kind)
    expected = {key: reference(root / "etc/nit", args.system, kind, key) for key in KEYS}
    payloads = collect(boot(work, args, SENT), expected)
    print("PASS exact receipts", *(len(data) for data in payloads.values()), "bytes")
    return payloads


def receiver(work, args, kind, own, other, foreign):
    print("Receiver", args.system, kind, flush=True)
    # QEMU never shared a directory with the sender. The host's immutable
    # input tree contains no profile generations, passwords or user state.
    root = work / "root"
    require(not any((root / "home/demo").iterdir()), "unexpected user data before import")
    inbox = root / "etc/nit/incoming"
    inbox.mkdir()
    original = own["second"]
    require(original != other["second"], "incorrect comparison recipe")
    data = {
        **own,
        "bad-recipe": other["second"],
        "bad-append": original + b"\n",
        "bad-truncate": original[:-1],
        "bad-field": original.replace(b"profile.nith\t", b"../user.nith\t", 1),
        "bad-version": original.replace(b"export-1\t", b"export-2\t", 1),
        "bad-size": original.replace(b"options.nith\t", b"options.nith\t999", 1),
        "bad-mixed": original[:original.index(b"nit.lock\t")] + own["first"][own["first"].index(b"nit.lock\t"):],
    }
    if foreign:
        data["bad-platform"] = foreign["second"]
    require(len(set(data.values())) == len(data), "a negative control did not change the receipt")
    for name, value in data.items():
        dest = inbox / name
        dest.write_bytes(value)
        dest.chmod(0o444)
    serial = boot(work, args, RECEIVED)
    require(b"NIT-XFER" not in serial, "receiver unexpectedly emitted export frames")
    if foreign:
        print("PASS genuine other-platform receipt rejected")


def preflight(args):
    """Report absent local inputs before starting any VM. Never build or fetch here."""
    prefix = "arm64-" if args.system == ARM.system else ""
    steps = [(args.package, "source-package"), (args.component, "source-component-package")]
    steps.extend((args.outputs / f"{name}-{args.system}.nar", "source-variant-pair")
                 for name in (variants.NAME, variants.ALT))
    missing = list(dict.fromkeys(prefix + step for path, step in steps if not path.is_file()))
    require(not missing, "missing local NARs for " + args.system + ", prepare with " +
            " then ".join("make " + target for target in missing))


def platforms(args):
    targets = [args]
    if args.also_arm:
        require(args.system == HOST.system and args.arm_session and args.arm_package and args.arm_component,
                "--also-arm needs x86-64 inputs plus the three ARM64 paths")
        arm = argparse.Namespace(**vars(args))
        arm.system, arm.kernel = ARM.system, None
        arm.session, arm.package, arm.component = args.arm_session, args.arm_package, args.arm_component
        targets.append(arm)
    for target in targets:
        preflight(target)
    return targets


def exercise(args):
    targets = platforms(args)
    with tempfile.TemporaryDirectory(prefix="nit-transfer-") as directory:
        root = Path(directory)
        sent = {}
        for target in targets:
            for kind in KINDS:
                work = root / (target.system + "-" + kind)
                sent[target.system, kind] = sender(work, target, kind)
        for target in targets:
            peer = HOST.system if target.system == ARM.system else ARM.system
            for kind, other in zip(KINDS, reversed(KINDS), strict=True):
                work = root / (target.system + "-" + kind)
                receiver(work, target, kind, sent[target.system, kind], sent[target.system, other],
                         sent.get((peer, kind)))


def parser():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("package", "component", "nit", "session", "outputs", "engine"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    p.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    p.add_argument("--also-arm", action="store_true", help="test real receipts from the other platform")
    for option in ("arm-session", "arm-package", "arm-component", "arm-metadata"):
        p.add_argument("--" + option, type=Path)
    build.target_options(p)
    return p


if __name__ == "__main__":
    arguments = parser()
    if not os.getuid() or not os.geteuid():
        arguments.error("use an ordinary build account")
    os.umask(0o022)
    try:
        exercise(arguments.parse_args())
    except sp.CalledProcessError as error:
        sys.exit(f"transfer: {Path(error.cmd[0]).name} failed with status {error.returncode}")
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"transfer: {error}")
