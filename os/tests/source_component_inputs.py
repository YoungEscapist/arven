#!/usr/bin/env python3
"""Offline checks for signed optional outputs. No guest or previously built NAR required."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import tempfile

from source_case import HOST, ARM, MIXED, NAME, REV, cli, digest, field, require, tsv
from source_components import ATTRIBUTE, COMPONENTS, Header, install_manifest
import local_index


def invoke(command, document=b"", *, error=None):
    result = sp.run(command, input=document, capture_output=True, timeout=15)
    message = result.stderr.decode("utf-8", "replace")
    if error is not None:
        require(result.returncode == 2 and error in message and not result.stdout,
                f"expected rejection containing {error!r} with no stdout, status {result.returncode}: {message[:270]}")
    else:
        require(result.returncode == 0, f"unexpected status {result.returncode}: {message[:270]}")
    return result.stdout


def check_pin(work, files, request, document, different, plan, signed, target, package, nodes):
    """Check all trust identities independently of nit's build lock renderer."""
    create = ["--print-build-lock", "--binary", "hello"]
    data = invoke([*request, *create], document)
    require(data == invoke([*plan, *create]), "CLI and Nith disagree on build identity")
    rows = [r.split("\t") for r in data.decode("ascii").splitlines()]

    def sha(name):
        return field(files[name].read_bytes())

    require(rows[0] == ["nit-build-lock-v1", REV, sha("index.tsv"), sha("recipe.tsv"),
                        target.system, target.system, package], "wrong signed inputs or target")
    require(rows[1] == ["keys", sha("index.pub"), sha("recipe.pub")], "wrong build signers")
    require([r[1] for r in rows if r[0] == "node"] == nodes, "build graph depends on local cache")
    require([r[1] for r in rows if r[0] == "binary"] == ["hello"], "wrong binary package")
    require(["selection", field(signed)] in rows and
            [r[1:] for r in rows if r[0] == "package"] ==
            [r.split("\t") for r in signed.decode("ascii").splitlines()[1:]],
            "wrong profile selection")
    path = work / (nodes[-1] + ".build.lock")
    path.write_bytes(data)
    need = ["--require-build-lock", path, "--binary", "hello"]
    require(invoke([*request, "--print-lock", *need], document) == signed, "changed profile lock")
    invoke([*request, *need], different, error="build lock mismatch")
    invoke([*request, *need[:2]], document, error="build lock mismatch")
    require(path.read_bytes() == data, "planner changed the build lock")
    return need


def exercise(work, args, target, other):
    header = Header.expected(work, target.system)
    meta, inputs = work / "meta", work / "inputs"
    meta.mkdir()
    inputs.mkdir()
    install_manifest(meta, MIXED[target.system], header)
    files = {path.name: path for path in meta.iterdir()}
    plan = cli(args.nit, meta, inputs, target.system)
    lock = [*plan[:plan.index("--build-system")], "--inputs", inputs, "--nith-stdin", "--print-lock"]

    def compile_choice(system, flags):
        source = work / "choice.nith"
        source.write_text(f'source "{NAME}" {{ build_system = "{system}" system = "{system}" '
                          f'flags = {{ {flags} }} }}\n')
        return invoke([args.nith, "source-options", source])

    on = compile_choice(target.system, "header = true")
    off = compile_choice(target.system, "header = false")
    default = compile_choice(target.system, "")
    for document, extra in ((off, []), (default, []), (on, [ATTRIBUTE])):
        for binary in ([], ["hello"]):
            expected = local_index.lock_for(args.nit, files, [NAME, *extra, *binary], target=target.system)
            command = lock + (["--binary", *binary] if binary else [])
            require(invoke(command, document) == expected, "wrong signed component selection")
        invoke([*lock, "--binary", ATTRIBUTE], document, error="cannot name a source component")
    invoke(lock, compile_choice(other.system, "header = true"), error="platform mismatch")
    invoke(lock, compile_choice(target.system, "absent = true"), error="unknown flag absent")
    invoke([*lock, "--binary", NAME], off, error="duplicate package")
    invoke([*lock, "--binary", "absent"], off, error="package absent")
    signed = invoke([*lock, "--binary", "hello"], on)
    enabled = [*plan, "--flag", "header=1"]
    pinned = check_pin(work, files, lock[:-1], on, off, enabled, signed, target, NAME,
                       ["tool", "xxd", "header"])
    disabled = check_pin(work, files, lock[:-1], off, on, plan,
                         invoke([*lock, "--binary", "hello"], off), target, NAME, ["tool", "xxd"])
    invoke([*plan, *disabled, "--component-output", "header", "--verify-output"],
           error="component disabled in build lock")
    # Disabled components are still bound to their signed metadata.
    for prefix in ("recipe", "index"):
        for suffix in ("tsv", "sig", "pub"):
            path = files[f"{prefix}.{suffix}"]
            saved = path.read_bytes()
            path.write_bytes(bytes([saved[0] ^ 1]) + saved[1:])
            invoke(lock, off, error="invalid Ed25519 signature")
            invoke([*enabled, *pinned], error="invalid Ed25519 signature")
            path.write_bytes(saved)
        for suffix in ("tsv", "sig", "pub"):
            name = f"{prefix}.{suffix}"
            files[name].write_bytes((COMPONENTS / other.system / name).read_bytes())
        invoke(lock, on, error="platform mismatch" if prefix == "recipe" else "does not match signed index")
        install_manifest(meta, MIXED[target.system], header)

    check = [*plan, "--component-output", "header", "--verify-output"]
    path = inputs / (digest(header.nar) + ".nar")
    path.write_bytes(header.nar)
    require(invoke(check) == tsv([("verified-output", "header", header.out, field(header.nar), len(header.nar))]),
            "verified the wrong component")
    require(invoke([*enabled, *pinned, "--component-output", "header", "--verify-output"])
            == invoke(check), "wrong locked component")
    invoke([*plan, "--component-output", "absent", "--verify-output"], error="unknown output component")
    path.write_bytes(b"!" + header.nar[1:])
    invoke(check, error="output NAR hash or size mismatch")
    path.write_bytes(header.nar[:-1])
    invoke(check, error="output NAR size mismatch")
    path.unlink()
    path.symlink_to(work / "reference/bin/xxd-header")
    invoke(check, error="output NAR")
    path.unlink()
    tree = work / "reference"
    pack = [*plan, "--component-output", "header", "--pack-output", tree]
    require(invoke(pack) == header.nar, "component packing changed the approved bytes")
    require(invoke([*enabled, *pinned, "--component-output", "header", "--pack-output", tree])
            == header.nar, "wrong locked component bytes")
    tool = tree / "bin/xxd-header"
    tool.chmod(0o644)
    invoke(pack, error="shorter than signed NarSize")
    tool.write_bytes(b"!" + tool.read_bytes()[1:])
    tool.chmod(0o555)
    invoke(pack, error="output NAR hash or size mismatch")

    root = work / "unpublished"
    image = [args.nit, "source-image", "--root", root, *plan[2:]]
    invoke(image, error="component images must start with --empty")
    # The first NAR in store order is damaged regardless of architecture.
    for row in header.recipe.decode("ascii").splitlines():
        fields = row.split("\t")
        if fields[0] == "node":
            (inputs / (fields[3][7:] + ".nar")).write_bytes(b"!")
    invoke([*image[:2], "--empty", *image[2:]], error="output NAR size mismatch")
    require(not os.path.lexists(root) and not list(work.glob(".nit-source-image-*")), "partial image publication")
    print("PASS", target.system, "component and build locks, trust, target, output, packing and atomic publication failures")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--nit", required=True, type=Path)
    parser.add_argument("--nith", required=True, type=Path)
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary build account")
    args = parser.parse_args()
    for target, other in ((HOST, ARM), (ARM, HOST)):
        with tempfile.TemporaryDirectory(prefix="nit-component-inputs-") as directory:
            exercise(Path(directory), args, target, other)
