#!/usr/bin/env python3
"""Build a signed optional command or test its activation, only in RAM guests."""
import argparse
from dataclasses import replace
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

import vm_source_build as build
import vm_source_profile as profile
from source_case import ROOT, HOST, MIXED, NAME, cli, digest, field, require, tsv
from source_components import ATTRIBUTE, COMPONENTS, Header, install_manifest
import image
import local_index
import personal
import source_build_lock

BASE = ROOT / "configs/source/xxd-header.nith"


def read(path, limit):
    with personal.directory(path.parent) as parent:
        return personal.read(parent, path.name, limit)


def choose(args, meta, directory, source, *extra):
    document = sp.check_output([args.nith, "source-options", source], timeout=10)
    command = cli(args.nit, meta, directory, args.system)
    return sp.check_output([*command[:command.index("--build-system")], "--nith-stdin",
                            "--inputs", directory, *extra], input=document, timeout=15)


def options(work, args, target, header, meta, inputs):
    install_manifest(meta, target, header)
    files = {path.name: path for path in meta.iterdir()}
    choices = {}
    for enabled in (False, True):
        source = work / ("on.nith" if enabled else "off.nith")
        # Reference choices are independent of the editable example.
        source.write_text(f'source "{NAME}" {{ build_system = "{args.system}" system = "{args.system}" '
                          f'flags = {{ header = {str(enabled).lower()} }} }}\n')
        plan = choose(args, meta, inputs, source)
        require(b"node\txxd\tcached-nar\t" in plan, "the verified base must be reused")
        wanted = [NAME, "hello"]
        if enabled:
            wanted.append(ATTRIBUTE)
            status = b"cached-nar" if (inputs / (digest(header.nar) + ".nar")).exists() else b"plan-build"
            require(b"node\theader\t" + status + b"\t" in plan, "wrong header action")
            if status == b"plan-build":
                require(b"source\theader\tverified\t" + field(header.builder).encode() in plan,
                        "expected the pinned add-on source")
        else:
            require(b"node\theader\t" not in plan and b"node\ttool\t" not in plan, "unexpected builder")
        lock = choose(args, meta, inputs, source, "--print-lock", "--binary", "hello")
        expected = local_index.lock_for(args.nit, files, wanted, target=args.system)
        require(lock == expected, "Nith choice does not match the independently selected signed rows")
        choices[enabled] = lock
    return choices


def from_output(serial, expected):
    lines = serial.decode("ascii", "replace").splitlines()
    markers = [row for row in lines if row.startswith(("NIT-SOURCE ", "NIT-COMPONENT "))]
    if (markers != [
            "NIT-SOURCE Linux 7.4.0 ninit",
            "NIT-COMPONENT builder uid=1000 gid=1000 nnp=1",
            "NIT-COMPONENT inspector uid=1001, two verified outputs, C header checked",
            "NIT-COMPONENT nar " + expected.hex(),
            "NIT-COMPONENT complete",
    ] or "NIXITH-SHUTDOWN" not in lines or any(
            row.startswith("ninit: ") and row.endswith(" failed") for row in lines)):
        for row in lines[-22:]:
            print("".join(c for c in row if c.isprintable())[:155])
        raise ValueError("optional component build did not return the exact signed result")
    return bytes.fromhex(markers[3].removeprefix("NIT-COMPONENT nar "))


def verify(work, args, meta, header, data, name, pin=None):
    inputs = work / name
    inputs.mkdir()
    (inputs / (digest(header.nar) + ".nar")).write_bytes(data)
    command = cli(args.nit, meta, inputs, args.system)
    if pin:
        command.extend(["--flag", "header=1", *pin.args])
    reply = sp.check_output([*command, "--component-output", "header", "--verify-output"], timeout=15)
    require(reply == tsv([("verified-output", "header", header.out, field(header.nar), len(data))])
            and data == header.nar, "component verification mismatch")


def build_pair(work, args, header):
    case, _ = build.prepare_target(work, args, mixed=True)
    data = read(args.package, case.target.size)
    build.verify(work, args.nit, case, data, 0)
    inputs, meta = work / "inputs", work / "meta"
    (inputs / (digest(data) + ".nar")).write_bytes(data)
    (inputs / digest(header.builder)).write_bytes(header.builder)
    choices = options(work, args, case.target, header, meta, inputs)
    request = work / "request.nith"
    if args.options:
        request.write_bytes(read(args.options, 65536))
    else:
        request.write_text(BASE.read_text().replace(HOST.system, args.system))
    selection, pin = source_build_lock.bind(work, args, choose, meta, inputs, request)
    require(selection in choices.values(), "unexpected component selection")
    enabled = selection == choices[True]
    cached = enabled and args.archive and os.path.lexists(args.archive)
    if cached:
        saved = read(args.archive, len(header.nar))
        verify(work, args, meta, header, saved, "existing-addon", pin)
        (inputs / (digest(saved) + ".nar")).write_bytes(saved)
    plan = choose(args, meta, inputs, request, *pin.args)
    require(b"node\txxd\tcached-nar\t" in plan, "the base must stay cached")
    require((b"node\theader\t" in plan) == enabled, "unexpected header plan")
    print(args.system, "xxd-include: verified archive, reuse")
    if not enabled:
        pin.publish()
        print("header = false: keep hello and xxd-include, skip xxd-header")
        return
    print("header = true: add xxd-header INPUT OUTPUT to hello and xxd-include")
    if cached:
        require(b"node\theader\tcached-nar\t" in plan, "verified archive went unused")
        pin.publish()
        print("xxd-header: verified archive, reuse", field(header.nar))
        return
    require(b"node\theader\tplan-build\t" in plan, "no build requested for a missing component")
    print("xxd-header: missing signed output, build only this component", flush=True)
    if args.plan:
        pin.publish()
        return
    path = build.destination(args.archive) if args.archive else None
    initrd = build.populate(work, case, args, component=header)
    results = []
    for number in (1, 2):
        payload = from_output(build.launch(work, args, initrd), header.nar)
        verify(work, args, meta, header, payload, f"addon-{number}", pin)
        print(f"PASS RAM build {number}, ninit, uid 1000/1001, verified C header and NAR", flush=True)
        results.append(payload)
    require(results[0] == results[1], "the two builds differ")
    if path:
        target = replace(case.target, expected=field(header.nar), size=len(header.nar))
        build.export(path, results[0], results[1], target)
    print("PASS two byte-identical builds", len(header.nar), field(header.nar))


PHASES = profile.PHASES[:4] + [
    "disabled header retained hello and xxd",
    "rejected unknown option and linked source without changing the pair",
    "component selection recovered after package switch",
    "header enabled with verified user command and service output",
    "disabled header by option and restored it with rollback",
    "active component options survived draft removal, pending change refusal, recovery and rollback",
    "removed header and service, draft and worker retained",
    "source publication interrupted before and after rename, names and duplicates rejected",
    "both saved component projects restored after rollback, worker retained",
    "complete",
]


def stage(work, args, header):
    args.mixed, args.image_only = True, False
    root = profile.stage_tree(work, args)
    meta, inputs = root / "etc/nit", root / "input"
    data = read(args.activate, len(header.nar))
    require(data == header.nar, "unexpected component archive")
    (inputs / (digest(data) + ".nar")).write_bytes(data)
    for name in ("source.lock", "binary.lock"):
        (meta / name).unlink()
    choices = options(work, args, MIXED[args.system], header, meta, inputs)
    verify(work, args, meta, header, data, "addon-ready")
    (meta / "available.lock").write_bytes(choices[True])
    (meta / "without-header.lock").write_bytes(choices[False])
    shutil.copyfile(work / "on.nith", meta / "header-options.nith")
    shutil.copyfile(COMPONENTS / "header.nith", meta / "header.nith")
    shutil.copyfile(COMPONENTS / "check", meta / "component-check")
    return root


def activate(work, args, header):
    root = stage(work, args, header)
    output = work / "component.cpio"
    image.cpio(root, output)
    profile.report(build.launch(work, args, output), PHASES)


def parser():
    cli_parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("package", "nit", "session"):
        cli_parser.add_argument("--" + name, type=Path, required=True)
    cli_parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    cli_parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    mode = cli_parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="show the work without running guests")
    mode.add_argument("--activate", type=Path, help="test both selections using a previously built component")
    cli_parser.add_argument("--archive", type=Path, help="reuse a verified NAR or publish a new one")
    cli_parser.add_argument("--options", type=Path, help="Nith choice for planning or building")
    source_build_lock.options(cli_parser)
    build.target_options(cli_parser)
    return cli_parser


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("use an ordinary build account")
    arguments = parser()
    args = arguments.parse_args()
    source_build_lock.validate(arguments, args)
    if args.activate and (args.options or args.archive):
        arguments.error("--activate is a separate profile test")
    os.umask(0o022)
    try:
        with tempfile.TemporaryDirectory(prefix="nit-component-") as directory:
            work = Path(directory)
            header = Header.expected(work, args.system)
            if args.activate:
                activate(work, args, header)
            else:
                build_pair(work, args, header)
    except sp.CalledProcessError as error:
        sys.exit(f"component: {Path(error.cmd[0]).name} failed with status {error.returncode}")
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"component: {error}")
