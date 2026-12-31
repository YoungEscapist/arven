#!/usr/bin/env python3
"""Verify the system and user Nith inputs actually shipped in the unprivileged VM."""
import argparse
import hashlib
from itertools import product
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

from system_policy import graph, image, oracle, root, vm_diff


def verify(work, engine, directory):
    meta = image.validate(directory)
    if meta.get("console_uid") != 1000 or meta["kernel"] != "7.4.0":
        raise AssertionError("not a Linux 7.4.0 demo session")
    sources = {"system": root / "configs/console/user.nith"}
    sources.update({name: root / "configs/user" / (name + ".nith") for name in ("services", "greeting")})
    included = {f"etc/nixith/user/{name}.nith".encode(): sources[name] for name in ("services", "greeting")}
    for path in (root / "boot/user").iterdir():
        included[b"bin/" + os.fsencode(path.name)] = path
    collected = dict.fromkeys(included)
    services, _ = vm_diff.contents(directory, meta, collect=collected)
    for name, path in included.items():
        if collected[name] != path.read_bytes():
            raise AssertionError(f"unmatched user console input: {path.name}")
    examples = {}
    for name, entry in sources.items():
        output = work / name
        image.run(image.nith, "system" if name == "system" else "compile", entry, output)
        if name == "system":
            if (output / "nit.lock").read_bytes() != (directory / "nit.lock").read_bytes():
                raise AssertionError("system package lock changed")
            output = output / "services"
        plan = output / "plan"
        actual = plan.read_bytes()
        dispatch = (output / "dispatch").read_bytes()
        if name == "system" and (services.get("plan") != actual or
                                 services.get("dispatch") != hashlib.sha256(dispatch).digest()):
            raise AssertionError("saved system graph differs from its Nith input")
        image.run(sys.executable, image.ninit / "ninit/verify.py", engine, plan)
        if (output / "dispatch").read_bytes() != dispatch:
            raise AssertionError(f"{name}: dispatch mismatch")
        if name != "system":
            examples[name] = ({"plan": actual}, graph(actual))
    rules = oracle.policy(engine, max(len(data[1]) for data in examples.values()))
    ordered = 0
    for a, b in product(examples, repeat=2):
        before, old = examples[a]
        after, new = examples[b]
        diff, steps = vm_diff.graph(before, after)
        ordered += oracle.check(old, new, rules, steps)
        for verb, output in (("diff", diff), ("plan", steps)):
            if output != image.run(image.nith, verb, sources[a], sources[b]).splitlines():
                raise AssertionError(f"compiled and source {verb} mismatch, {a} -> {b}")
        if "stop worker" in steps:
            raise AssertionError("worker should survive the session change")
    # Reject more permissive launch flags even through the low-level helper.
    for cmd in ([root / "preview", "user", "--network"],
                [sys.executable, root / "tools/console.py", directory, "--network"]):
        env = dict(os.environ, NIXITH_USER=str(directory), QEMU="/missing/qemu")
        result = sp.run(cmd, capture_output=True, timeout=5, env=env)
        if result.returncode != 2 or b"offline" not in result.stderr:
            raise AssertionError((cmd, result.stderr))
    print("PASS Rattle system and two user plans, 4 user transitions,",
          ordered, "ordering checks, exact guest inputs and offline launch guards")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory() as tmp:
        verify(Path(tmp), os.environ.get("ENGINE") or "nixith-policy", args.directory.absolute())
