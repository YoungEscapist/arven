#!/usr/bin/env python3
"""Check all pairs of real ninit profile plans with the local Rattle engine."""
import argparse
import hashlib
from itertools import product
import mmap
import os
from pathlib import Path
import stat
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import arm64_runtime  # noqa: E402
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


def check_arm64(directory, work, sources):
    # The demo manifest contains a single digest covering the entire initrd.
    # Only the initial graph is compiled into it. Applying report uses its source.
    arm64_runtime.validate(directory)
    system = work / "arm64-system"
    lock = (system / "nit.lock").read_bytes()
    if (directory / "nit.lock").read_bytes() != lock:
        raise AssertionError("arm64-system: saved package lock differs from source")
    expected = {
        b"etc/nixith/services/plan": (system / "services/plan").read_bytes(),
        b"etc/nixith/services/dispatch": (system / "services/dispatch").read_bytes(),
        b"etc/nixith/source/system.nith": sources["arm64-system"].read_bytes(),
        b"etc/nixith/source/report.nith": sources["arm64-report"].read_bytes(),
        b"etc/nixith/source/nit.lock": lock,
        b"etc/nixith/source/catalog.lock": (work / "arm64-report/nit.lock").read_bytes(),
    }
    seen = set()
    offset = 0
    with (directory / "initrd").open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for _ in image.parts:
            for name, mode, start, end in vm_diff.records(data, offset):
                if name is None:
                    offset = end
                    break
                if name in expected:
                    if (name in seen or not stat.S_ISREG(mode) or end - start != len(expected[name])
                            or data[start:end] != expected[name]):
                        raise AssertionError(f"arm64: unexpected or changed file {name!r}")
                    seen.add(name)
        if offset != len(data) or seen != expected.keys():
            raise AssertionError("arm64: extra layers or missing profile files")


def exercise(directory, engine, cross=None, arm64=None):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        examples = {}
        saved_profiles = {name: directory / name for name in ("ninit", "apps", "tools", "iwc", "dwr-rattle")}
        saved_profiles["cross"] = cross
        sources = {name: root / "configs/console" / (name + ".nith")
                   for name in (*saved_profiles, "system", "report")}
        for name in ("system", "report"):
            sources["arm64-" + name] = root / "configs/arm64" / (name + ".nith")
        for name, entry in sources.items():
            project = work / name
            image.run(image.nith, "system", entry, project)
            target = arm64_runtime.TARGET if name.startswith("arm64-") else "x86_64-linux"
            lock = (project / "nit.lock").read_bytes()
            header = lock.partition(b"\n")[0].split(b"\t")
            if (len(header) != 6 or header[:2] != [b"nit-lock-v1", b"nit-index-v1"]
                    or header[3] != target.encode()):
                raise AssertionError(f"{name}: expected a {target} package lock")
            plan = project / "services/plan"
            actual = plan.read_bytes()
            dispatch = plan.with_name("dispatch").read_bytes()
            saved = saved_profiles.get(name)
            if saved is not None:
                service, _ = vm_diff.contents(saved, image.validate(saved))
                if service.get("plan") != actual:
                    raise AssertionError(f"{name}: saved service plan differs from source")
                if service.get("dispatch") != hashlib.sha256(dispatch).digest():
                    raise AssertionError(f"{name}: saved dispatch table differs from source")
                if lock != (saved / "nit.lock").read_bytes():
                    raise AssertionError(f"{name}: saved package lock differs from source")
            image.run(sys.executable, image.ninit / "ninit/verify.py", engine, plan)
            if plan.with_name("dispatch").read_bytes() != dispatch:
                raise AssertionError(f"{name}: dispatch mismatch")
            examples[name] = ({"plan": actual}, graph(actual))

        if arm64 is not None:
            check_arm64(arm64, work, sources)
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
              f"{ordered} ordering checks, lock platforms and source/compiled agreement")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--cross", type=Path, help="also check the saved cross image against its Nith source")
    parser.add_argument("--arm64", type=Path, help="also check the ARM64 demo graph and embedded examples")
    options = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    exercise(options.directory, os.environ.get("ENGINE") or "nixith-policy", options.cross, options.arm64)
