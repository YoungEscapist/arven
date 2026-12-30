#!/usr/bin/env python3
"""Real Nith frontend, authenticated nit planner and independent Rattle checks."""
import argparse
from pathlib import Path
import os
import subprocess as sp
import tempfile

from source_case import ROOT, HOST, ARM, MIXED, digest, require

EXAMPLES = ROOT / "configs/source"


def run(args, data=b"", *, refusal=None):
    child = sp.run(args, input=data, capture_output=True, timeout=15, env={"PATH": "", "LC_ALL": "C"})
    if refusal is None:
        require(child.returncode == 0 and not child.stderr, f"plan failed: {child.stderr[:200]!r}")
    else:
        require(child.returncode != 0 and not child.stdout and refusal in child.stderr,
                f"expected refusal {refusal!r}: {child.returncode}, {child.stderr[:200]!r}")
    return child.stdout


def signed(args, meta, directory):
    return [args.nit, "source-plan", "--index", meta / "index.tsv", "--index-key", meta / "index.pub",
            "--index-signature", meta / "index.sig", "--recipe", meta / "recipe.tsv",
            "--recipe-key", meta / "recipe.pub", "--recipe-signature", meta / "recipe.sig",
            "--inputs", directory]


def exercise(args, work):
    profile = work / "options.nith"
    compiler = [args.nith, "source-options", profile]
    plan = signed(args, args.fixture, args.fixture / "inputs")
    normal = [*plan, "--package", "plan-demo", "--build-system", HOST.system, "--system", HOST.system]
    via_nith = [*plan, "--nith-stdin"]
    template = (EXAMPLES / "plan-demo.nith").read_text()
    for checks, strict in ((0, 0), (1, 0), (1, 1), (0, 1)):
        source = template.replace("checks = true", f"checks = {str(bool(checks)).lower()}")
        source = source.replace("strict = false", f"strict = {str(bool(strict)).lower()}")
        profile.write_text(source)
        request = run(compiler)
        expected = (f"nith-source-options-1\tplan-demo\tx86_64-linux\tx86_64-linux\t2\n"
                    f"flag\tchecks\t{checks}\nflag\tstrict\t{strict}\n").encode()
        require(request == expected, "non-canonical compiler output")
        invalid = strict and not checks
        query = f"start 1 {strict} {checks}\n".encode()
        require(run([args.engine], query) == (b"1\n" if invalid else b"0\n"), "Rattle mismatch")
        if invalid:
            run(via_nith, request, refusal=b"requires checks=1")
            print("PASS strict without checks refused before any plan")
            continue
        direct = run([*normal, "--flag", f"checks={checks}", "--flag", f"strict={strict}"])
        rendered = run(via_nith, request)
        require(rendered == direct, "CLI and compiled Nith plans differ")
        nodes = [r.split(b"\t")[1] for r in rendered.splitlines() if r.startswith(b"node\t")]
        expected_nodes = [b"base", b"helper"] + [b"runner"] * checks + [b"strict"] * strict + [b"demo"]
        require(nodes == expected_nodes, "unexpected graph")
        for action, expected_state in ((b"--checks", checks), (b"--skip-checks", not checks),
                                       (b"--strict", strict)):
            require((b"arg\tdemo\t" + action + b"\n" in rendered) == bool(expected_state),
                    "wrong feature arguments")
        print(f"PASS checks={checks} strict={strict} " + " ".join(n.decode() for n in nodes))
    profile.write_text(template.replace("checks = true", "checks = true checks = false"))
    run(compiler, refusal=b"")
    run(via_nith, b"", refusal=b"invalid nith-source-options-1")
    profile.write_text(template.replace("strict = false", "undefined = true"))
    run(via_nith, run(compiler), refusal=b"unknown flag undefined")
    profile.write_text(template.replace("plan-demo", "xxd-include"))
    run(via_nith, run(compiler), refusal=b"recipe package mismatch")
    profile.write_text(template.replace("x86_64-linux", "aarch64-linux"))
    run(via_nith, run(compiler), refusal=b"recipe platform mismatch")
    # Ordinary user/system requests must never silently discard source options.
    profile.write_text(template)
    for mode in ("check", "requests"):
        run([args.nith, mode, profile], refusal=b"")
    run([args.nith, "requests", "--user", profile], refusal=b"")
    print("PASS invalid choices, identity mismatch and ordinary profile use refused")

    base = (EXAMPLES / "xxd-include.nith").read_text()
    for target in (HOST, ARM, *MIXED.values()):
        local = work / (("mixed-" if target.binary else "single-") + target.system)
        local.mkdir()
        # The platform and flags come from Nith. Trusted keys and directories never do.
        for kind in ("index", "recipe"):
            pin = getattr(target, kind + "_key")
            require(digest((target.fixture / (kind + ".pub")).read_bytes()) == pin, "unexpected key")
        argv = signed(args, target.fixture, local)
        doc = base.replace(HOST.system, target.system)
        profile.write_text(doc)
        compiled = run(compiler)
        plain = [*argv, "--package", "xxd-include", "--build-system", target.system,
                 "--system", target.system]
        interpreted = [*argv, "--nith-stdin"]
        result = run(interpreted, compiled)
        require(result == run(plain) and b"node\txxd\tplan-build\t" in result,
                "unexpected signed xxd-include plan")
        profile.write_text(doc.replace("flags = {}", "flags = { checks = true }"))
        run(interpreted, run(compiler), refusal=b"unknown flag checks")
        require(not list(local.iterdir()), "planner wrote to inputs")
        artifact = args.arm_nar if target.system == ARM.system else args.nar
        if artifact is not None:
            data = artifact.read_bytes()
            require(len(data) == target.size and "sha256:" + digest(data) == target.expected,
                    "prebuilt NAR mismatch")
            (local / (digest(data) + ".nar")).write_bytes(data)
            cached = run(interpreted, compiled)
            require(cached == run(plain) and b"node\txxd\tcached-nar\t" in cached
                    and b"node\ttool\t" not in cached, "verified NAR not selected")
        print("PASS", target.system, "mixed" if target.binary else "single", "xxd-include",
              "with verified NAR" if artifact is not None else "plan only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for option in ("nith", "nit", "fixture", "engine", "nar", "arm-nar"):
        parser.add_argument("--" + option, type=Path, required=option not in ("nar", "arm-nar"))
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary build account")
    with tempfile.TemporaryDirectory(prefix="nith-source-") as directory:
        exercise(parser.parse_args(), Path(directory))
