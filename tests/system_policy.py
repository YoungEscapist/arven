#!/usr/bin/env python3
"""Check all pairs of real ninit profile plans with the local Rattle engine."""
import argparse
import hashlib
from itertools import product
import os
from pathlib import Path
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import image  # noqa: E402
import vm_diff  # noqa: E402

sys.path.insert(0, str(image.ninit / "tests"))
import verified_transitions as oracle  # noqa: E402


def graph(data):
    # Nith v1–5 add fields between the original header and argv. Strip the
    # rank and pad the missing suffix with the compiler's default values.
    lines = data.decode().removesuffix("\n").split("\n")
    width = {"ninit-1": 11, "ninit-2": 14, "ninit-3": 18, "ninit-4": 22, "ninit-5": 23}[lines[0]]
    default = ["0", "0", "0", "", "", "0", "-", "", "0", "0", "", ""]
    result = {}
    kinds = {"+": "requires", "?": "wants", ">": "after"}
    for record in lines[1:]:
        fields = record.split("\0")
        name = fields[0]
        first = width
        if width >= 18:
            first += int(fields[16]) + (0 if fields[17] == "-" else int(fields[17]))
        if len(fields) != first + int(fields[9]) + int(fields[10]) or name in result:
            raise ValueError("unexpected compiled unit")
        edges = {}
        for edge in fields[7].split():
            edges.setdefault(kinds[edge[0]], []).append(edge[1:])
        signature = tuple(fields[2:first] + default[width - 11:] + fields[first:])
        result[name] = (signature, edges)
    return result


def exercise(directory, engine, cross=None):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        examples = {}
        sources = {}
        for name in ("ninit", "apps", "tools", "iwc", "dwr-rattle", "system", "report", "cross"):
            entry = root / "configs/console" / (name + ".nith")
            sources[name] = entry
            project = work / name
            image.run(image.nith, "system", entry, project)
            plan = project / "services/plan"
            actual = plan.read_bytes()
            dispatch = plan.with_name("dispatch").read_bytes()
            saved = cross if name == "cross" else directory / name
            if name not in ("system", "report") and saved is not None:
                service, _ = vm_diff.contents(saved, image.validate(saved))
                if service.get("plan") != actual:
                    raise AssertionError(f"{name}: saved service plan differs from source")
                if service.get("dispatch") != hashlib.sha256(dispatch).digest():
                    raise AssertionError(f"{name}: saved dispatch table differs from source")
                if (project / "nit.lock").read_bytes() != (saved / "nit.lock").read_bytes():
                    raise AssertionError(f"{name}: saved package lock differs from source")
            image.run(sys.executable, image.ninit / "ninit/verify.py", engine, plan)
            if plan.with_name("dispatch").read_bytes() != dispatch:
                raise AssertionError(f"{name}: dispatch mismatch")
            examples[name] = ({"plan": actual}, graph(actual))

        rules = oracle.policy(engine, max(len(data[1]) for data in examples.values()))
        ordered = 0
        for a, b in product(examples, repeat=2):
            first, old = examples[a]
            second, new = examples[b]
            definitions, steps = vm_diff.graph(first, second)
            try:
                ordered += oracle.check(old, new, rules, steps)
                for verb, output in (("diff", definitions), ("plan", steps)):
                    expected = image.run(image.nith, verb, sources[a], sources[b]).splitlines()
                    if output != expected:
                        raise AssertionError(f"{verb} from sources differs from saved plans")
            except AssertionError as error:
                raise AssertionError(f"{a} -> {b}: {error}") from error
        print(f"PASS Rattle checks on {len(examples)} profiles, {len(examples)**2} directed pairs, "
              f"{ordered} ordering checks, source/compiled agreement")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--cross", type=Path, help="also check the saved cross image against its Nith source")
    options = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    exercise(options.directory, os.environ.get("ENGINE") or "nixith-policy", options.cross)
