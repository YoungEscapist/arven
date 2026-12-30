#!/usr/bin/env python3
"""Select one implementation of xxd-render, build only missing NARs in offline VMs."""
import argparse
from dataclasses import replace
from itertools import product
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

import vm_source_build as build
import vm_source_profile as profile
from source_case import ROOT, HOST, MIXED, cli, digest, field, require, tsv
from source_variants import ALT, FLAG, NAME, VARIANTS, Pair
from vm_source_components import read
import image
import local_index
import source_build_lock

DEFAULT = ROOT / "configs/source/xxd-render.nith"


def command(args, meta, inputs):
    return cli(args.nit, meta, inputs, args.system, package=NAME)


def from_nith(args, meta, inputs, source, *extra):
    document = sp.check_output([args.nith, "source-options", source], timeout=10)
    plan = command(args, meta, inputs)
    return sp.check_output([*plan[:plan.index("--build-system")], "--nith-stdin",
                            "--inputs", inputs, *extra], input=document, timeout=15)


def oracle(binary):
    rows = sp.check_output([binary], stdin=sp.DEVNULL, timeout=10)
    expected = {(flag, base, alt): int(base == 1 - flag and alt == flag)
                for flag, base, alt in product((0, 1), repeat=3)}
    want = "".join(f"{f} {b} {a} {v}\n" for (f, b, a), v in expected.items()).encode("ascii")
    require(rows == want, "unexpected Rattle selection table")
    return {tuple(row[:3]): row[3] for row in (list(map(int, line.split())) for line in rows.splitlines())}


def selections(work, args, pair, meta, inputs):
    pair.install(meta, args.system)
    files = {path.name: path for path in meta.iterdir()}
    valid = oracle(args.engine)
    choices = {}
    for item in (pair.plain, pair.array):
        source = work / (item.node + ".options.nith")
        source.write_text(f'source "{NAME}" {{ build_system = "{args.system}" system = "{args.system}" '
                          f'flags = {{ {FLAG} = {str(item.enabled).lower()} }} }}\n')
        lock = from_nith(args, meta, inputs, source, "--print-lock", "--binary", "hello")
        names = {line.split("\t")[0] for line in lock.decode("ascii").splitlines()[1:]}
        require(valid[item.enabled, NAME in names, ALT in names] == 1, "Rattle rejected variant selection")
        expected = local_index.lock_for(args.nit, files, ["hello", item.attr], target=args.system)
        require(lock == expected, "Nith selection differs from the signed index")
        choices[item.node] = lock
    return choices


def check_plan(args, meta, inputs, source, item, pin):
    plan = from_nith(args, meta, inputs, source, *pin.args)
    rows = [line.split("\t") for line in plan.decode("ascii").splitlines()]
    require([r for r in rows if r[0] == "variant"] == [["variant", FLAG, item.attr, item.node]],
            "unexpected variant selection")
    cached = (inputs / (digest(item.nar) + ".nar")).exists()
    graph = [(item.node, "cached-nar")] if cached else (
        [("tool", "cached-nar")] + ([("xxd", "cached-nar")] if item.enabled else [])
        + [(item.node, "plan-build")])
    require([(r[1], r[2]) for r in rows if r[0] == "node"] == graph, "unexpected variant build graph")
    require([r[3:] for r in rows if r[:2] == ["node", item.node]]
            == [[item.out, field(item.nar), str(len(item.nar))]], "wrong planned output")
    if not cached:
        require([r[2] for r in rows if r[0] == "dep"] == (["tool", "xxd"] if item.enabled else ["tool"]),
                "unexpected variant dependencies")
        require(["source", item.node, "verified", field(item.builder)] in rows, "unverified builder")


def verify(work, args, meta, item, data, name, pin=None):
    inputs = work / name
    inputs.mkdir()
    (inputs / (digest(item.nar) + ".nar")).write_bytes(data)
    reply = sp.check_output([*command(args, meta, inputs), "--flag", f"{FLAG}={int(item.enabled)}",
                             *(pin.args if pin else ()), "--verify-output"], timeout=15)
    require(reply == tsv([("verified-output", item.node, item.out, field(item.nar), len(data))])
            and data == item.nar, "variant verification mismatch")


def payload(serial, item):
    lines = serial.decode("ascii", "replace").splitlines()
    markers = [line for line in lines if line.startswith(("NIT-SOURCE ", "NIT-VARIANT "))]
    if (markers != [
            "NIT-SOURCE Linux 7.4.0 ninit",
            f"NIT-VARIANT builder uid=1000 gid=1000 nnp=1 c_array={int(item.enabled)}",
            "NIT-VARIANT inspector uid=1001, selected implementation and alternate rejection verified",
            "NIT-VARIANT nar " + item.nar.hex(),
            "NIT-VARIANT complete",
    ] or "NIXITH-SHUTDOWN" not in lines or any(
            row.startswith("ninit: ") and row.endswith(" failed") for row in lines)):
        for row in lines[-22:]:
            print("".join(c for c in row if c.isprintable())[:155], file=sys.stderr)
        raise ValueError("the RAM build did not return the signed variant")
    return bytes.fromhex(markers[3].removeprefix("NIT-VARIANT nar "))


def archive(args, item):
    return args.outputs / f"{item.attr}-{args.system}.nar"


def build_one(work, args, pair, selected):
    case, _ = build.prepare_target(work, args, mixed=True)
    inputs, meta = work / "inputs", work / "meta"
    choices = selections(work, args, pair, meta, inputs)
    request = work / "choice.nith"
    if selected:
        request.write_bytes((work / (selected.node + ".options.nith")).read_bytes())
    elif args.options:
        request.write_bytes(read(args.options, 65536))
    else:
        request.write_text(DEFAULT.read_text().replace(HOST.system, args.system))
    selection, pin = source_build_lock.bind(work, args, from_nith, meta, inputs, request)
    [item] = [option for option in (pair.plain, pair.array) if choices[option.node] == selection]
    path = archive(args, item)
    if os.path.lexists(path):
        data = read(path, len(item.nar))
        verify(work, args, meta, item, data, "saved", pin)
        (inputs / (digest(item.nar) + ".nar")).write_bytes(data)
        check_plan(args, meta, inputs, request, item, pin)
        pin.publish()
        print("PASS", args.system, item.attr, "verified archive, reuse", field(data))
        return
    (inputs / digest(item.builder)).write_bytes(item.builder)
    if item.enabled:
        # Keep the plain implementation independent of the xxd-include NAR.
        data = read(args.package, case.target.size)
        parent = work / "base-meta"
        shutil.copytree(case.target.fixture, parent)
        # Reconstruct the tree only after verifying it against the original
        # signed base recipe. Retain the checked NAR for stage_base().
        checked = work / "result-0"
        checked.mkdir()
        (checked / (case.target.expected[7:] + ".nar")).write_bytes(data)
        result = sp.check_output([*cli(args.nit, parent, checked, args.system), "--verify-output"], timeout=15)
        require(result == tsv([("verified-output", "xxd", case.out, case.target.expected, case.target.size)]),
                "wrong base output")
        (inputs / (digest(data) + ".nar")).write_bytes(data)
    check_plan(args, meta, inputs, request, item, pin)
    pin.publish()
    print(args.system, item.attr, "build with", "busybox + xxd-include" if item.enabled else "busybox",
          "->", item.out, flush=True)
    if args.plan:
        return
    args.outputs.mkdir(parents=True, mode=0o700, exist_ok=True)
    target = build.destination(path)
    initrd = build.populate(work, case, args, variant=item)
    results = []
    for number in (1, 2):
        data = payload(build.launch(work, args, initrd), item)
        verify(work, args, meta, item, data, f"build-{number}", pin)
        print(f"PASS {args.system} {item.attr}, RAM build {number}, ninit, uid 1000/1001", flush=True)
        results.append(data)
    spec = replace(case.target, expected=field(item.nar), size=len(item.nar))
    build.export(target, results[0], results[1], spec)
    print("PASS byte-identical verified builds", len(item.nar), field(item.nar))


PHASES = profile.PHASES[:4] + [
    "closed output did not interrupt apply, status or plan, full device reported",
    "hex selected, one command plus hello, no xxd dependency",
    "joint selection and unknown flags refused without changing generations",
    "interruption recovered the original command and service",
    "C array selected under the same name with its extra dependency",
    "reverse switch and rollback restored the exact path and worker",
    "active variant options survived draft edits, pending change refusal, recovery and rollback",
    "same selection retained both generations and the draft",
    "saved variant project rejected changed files and links, restored both choices",
    "complete",
]


def stage(work, args, pair):
    args.mixed, args.image_only = True, False
    root = profile.stage_tree(work, args)
    meta, inputs = root / "etc/nit", root / "input"
    for name in ("source.lock", "binary.lock"):
        (meta / name).unlink()
    choices = selections(work, args, pair, meta, inputs)
    files = {path.name: path for path in meta.iterdir()}
    full = local_index.lock_for(args.nit, files, ["hello", NAME, ALT], target=args.system)
    (meta / "available.lock").write_bytes(full)
    (meta / "variants").write_text(NAME + "\n")
    for item in (pair.plain, pair.array):
        data = read(archive(args, item), len(item.nar))
        verify(work, args, meta, item, data, item.node + "-ready")
        (inputs / (digest(data) + ".nar")).write_bytes(data)
        (meta / (item.node + ".lock")).write_bytes(choices[item.node])
        (meta / (item.node + ".out")).write_text(item.out + "\n")
        shutil.copyfile(work / (item.node + ".options.nith"), meta / (item.node + ".options.nith"))
        shutil.copyfile(VARIANTS / (item.node + ".nith"), meta / (item.node + ".nith"))
    (meta / "base.out").write_text(pair.array.env["NX_XXD"] + "\n")
    shutil.copyfile(VARIANTS / "check", meta / "variant-check")
    shutil.copyfile(VARIANTS / "hex.nith", meta / "profile.nith")
    return root


def activate(work, args, pair):
    root = stage(work, args, pair)
    output = work / "variants.cpio"
    image.cpio(root, output)
    profile.report(build.launch(work, args, output), PHASES)


def parser():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("package", "nit", "session", "outputs", "engine"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    p.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--activate", action="store_true")
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--both", action="store_true")
    choice.add_argument("--options", type=Path)
    source_build_lock.options(p)
    build.target_options(p)
    return p


def exercise(work, args):
    pair = Pair.expected(work, args.system)
    if args.activate:
        activate(work, args, pair)
        return
    for selection in ((pair.plain, pair.array) if args.both else (None,)):
        folder = work / (selection.node if selection else "request")
        folder.mkdir()
        build_one(folder, args, pair, selection)


if __name__ == "__main__":
    arguments = parser()
    args = arguments.parse_args()
    source_build_lock.validate(arguments, args)
    if not os.getuid() or not os.geteuid():
        arguments.error("use an ordinary build account")
    # Resolve the build destination before creating any missing directory.
    destination = args.outputs.resolve()
    if any(destination.is_relative_to(name) for name in ("/dev", "/sys", "/proc", "/nix")):
        arguments.error("choose a private build directory outside the system paths")
    if args.activate and (args.options or args.both):
        arguments.error("--activate is a separate profile test")
    os.umask(0o022)
    try:
        with tempfile.TemporaryDirectory(prefix="nit-variants-") as directory:
            exercise(Path(directory), args)
    except sp.CalledProcessError as error:
        sys.exit(f"variant: {Path(error.cmd[0]).name} failed with status {error.returncode}")
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"variant: {error}")
