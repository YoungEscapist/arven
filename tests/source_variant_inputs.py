#!/usr/bin/env python3
"""Check both signed variants, including inputs that must never produce a plan or generation."""
import argparse
from itertools import product
import os
from pathlib import Path
import tempfile

from source_case import HOST, ARM, digest, require, tsv, field
from source_component_inputs import check_pin, invoke
from source_variants import ALT, FLAG, NAME, Pair, VARIANTS
from vm_source_variants import command, oracle
import local_index


def exercise(work, args, target, other, valid):
    args.system = target.system
    pair = Pair.expected(work, target.system)
    meta, inputs = work / "meta", work / "inputs"
    meta.mkdir()
    inputs.mkdir()
    pair.install(meta, target.system)
    files = {path.name: path for path in meta.iterdir()}
    plan = command(args, meta, inputs)
    nith = [*plan[:plan.index("--build-system")], "--inputs", inputs, "--nith-stdin"]
    lock = [*nith, "--print-lock"]

    def compile_choice(system, flags):
        source = work / "choice.nith"
        source.write_text(f'source "{NAME}" {{ build_system = "{system}" system = "{system}" '
                          f'flags = {{ {flags} }} }}\n')
        return invoke([args.nith, "source-options", source])

    docs = {flag: compile_choice(target.system, f"c_array = {str(bool(flag)).lower()}") for flag in (0, 1)}
    default = compile_choice(target.system, "")
    require(invoke(lock, default) == invoke(lock, docs[0]), "wrong default implementation")
    for item in (pair.plain, pair.array):
        flag = int(item.enabled)
        direct = [*plan, "--flag", f"{FLAG}={flag}"]
        rendered = invoke(nith, docs[flag])
        require(rendered == invoke(direct), "different CLI and Nith plans")
        nodes = [r.split(b"\t")[1] for r in rendered.splitlines() if r.startswith(b"node\t")]
        require(nodes == ([b"tool", b"xxd", b"c"] if flag else [b"tool", b"hex"]), "wrong fresh graph")
        for binary in ([], ["hello"]):
            extra = ["--binary", *binary] if binary else []
            actual = invoke([*lock, *extra], docs[flag])
            for base, alt in product((0, 1), repeat=2):
                wanted = [NAME] * base + [ALT] * alt + binary
                reference = local_index.lock_for(args.nit, files, wanted, target=target.system) if wanted else None
                require((actual == reference) == bool(valid[flag, base, alt]), "Rattle disagrees with selection")
        pinned = check_pin(work, files, nith, docs[flag], docs[1 - flag], direct,
                           invoke([*lock, "--binary", "hello"], docs[flag]), target, NAME,
                           ["tool", "xxd", "c"] if flag else ["tool", "hex"])
        for attr in (NAME, ALT):
            invoke([*lock, "--binary", attr], docs[flag], error="cannot name a source variant")
        invoke([*plan, "--component-output", item.node, "--verify-output"], error="unknown output component")
        check = [*direct, "--verify-output"]
        nar = inputs / (digest(item.nar) + ".nar")
        nar.write_bytes(item.nar)
        require(invoke(check) == tsv([("verified-output", item.node, item.out, field(item.nar), len(item.nar))]),
                "verified the wrong implementation")
        require(invoke([*check, *pinned]) == invoke(check), "locked output mismatch")
        require(invoke([*direct, "--print-build-lock", "--binary", "hello"]) == pinned[1].read_bytes(),
                "cache hit modified the build lock")
        nar.write_bytes(b"!" + item.nar[1:])
        invoke(check, error="output NAR hash or size mismatch")
        invoke([*check, *pinned], error="output NAR hash or size mismatch")
        invoke(nith, docs[flag], error="hash")
        # A damaged inactive archive cannot change a different choice.
        invoke(nith, docs[1 - flag])
        nar.write_bytes((pair.plain if flag else pair.array).nar)
        invoke(check, error="output NAR size mismatch")
        nar.unlink()
        tree = work / ("reference-" + item.node)
        nar.symlink_to(tree / "bin" / NAME)
        invoke(check, error="output NAR")
        nar.unlink()
        require(invoke([*direct, "--pack-output", tree]) == item.nar, "wrong packed bytes")
        require(invoke([*direct, *pinned, "--pack-output", tree]) == item.nar, "wrong locked output")
        swapped = work / ("reference-hex" if flag else "reference-c")
        invoke([*direct, "--pack-output", swapped], error="signed")
    invoke(lock, compile_choice(other.system, "c_array = true"), error="platform mismatch")
    invoke(lock, compile_choice(target.system, "unknown = true"), error="unknown flag unknown")
    for prefix in ("recipe", "index"):
        for suffix in ("tsv", "sig", "pub"):
            path = files[f"{prefix}.{suffix}"]
            saved = path.read_bytes()
            path.write_bytes(bytes([saved[0] ^ 1]) + saved[1:])
            invoke(lock, docs[0], error="invalid Ed25519 signature")
            path.write_bytes(saved)
        for suffix in ("tsv", "sig", "pub"):
            name = f"{prefix}.{suffix}"
            files[name].write_bytes((VARIANTS / other.system / name).read_bytes())
        invoke(lock, docs[1], error="platform mismatch" if prefix == "recipe" else "does not match signed index")
        pair.install(meta, target.system)
    root = work / "unpublished"
    create = [args.nit, "source-image", "--root", root, *plan[2:]]
    invoke(create, error="variant images must start with --empty")
    for row in pair.recipe.decode("ascii").splitlines():
        fields = row.split("\t")
        if fields[0] == "node":
            (inputs / (fields[3][7:] + ".nar")).write_bytes(b"!")
    invoke([*create[:2], "--empty", *create[2:]], error="output NAR size mismatch")
    require(not os.path.lexists(root) and not list(work.glob(".nit-source-image-*")), "partial image publication")
    print("PASS", target.system, "eight Rattle choices, profile and build locks, graph, signatures, packing and refusal cases")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("nit", "nith", "engine"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary build account")
    valid = oracle(args.engine)
    for target, other in ((HOST, ARM), (ARM, HOST)):
        with tempfile.TemporaryDirectory(prefix="nit-variant-inputs-") as directory:
            exercise(Path(directory), args, target, other, valid)
