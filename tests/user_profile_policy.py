#!/usr/bin/env python3
"""Check both personal Nith graphs as shipped in each Linux 7.4.0 package layer."""
from contextlib import ExitStack
from itertools import product
import mmap
import os
from pathlib import Path
import stat
import sys
import tempfile

from system_policy import arm64_runtime as arm, graph, image, oracle, root, vm_diff
import home_vm
import local_index


BASES = {
    "x86_64-linux": Path(os.environ.get("NIXITH_USER", root / "build/user")).absolute(),
    arm.TARGET: Path(os.environ.get("NIXITH_USER_ARM64", root / "build/user-arm64")).absolute(),
}
PROFILES = {"profile": ("hello", "ripgrep"), "report": ("hello", "jq", "ripgrep")}
NINIT = Path(os.environ.get("NINIT_BIN", root / "build/user-bin")) / "ninit"


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def signed_inputs(work, base, meta, target):
    """Authenticate the index shipped with the boot VM against independent local inputs."""
    files = {name: work / name for name in local_index.FILES}
    recorded = {b"etc/nit/" + name.encode(): None for name in files}
    recorded[b"etc/nixith/user/services.nith"] = None
    recorded[b"profiles/1/nit.lock"] = None
    vm_diff.contents(base, meta, collect=recorded)
    source = recorded[b"etc/nixith/user/services.nith"]
    require(source == (root / "configs/user/services.nith").read_bytes(), "changed initial user plan")
    (work / "services.nith").write_bytes(source)
    image.run(image.nith, "compile", work / "services.nith", work / "boot")
    trusted = image.catalogue(base / "nit.lock")
    for name, file in files.items():
        data = recorded[b"etc/nit/" + name.encode()]
        require(data == trusted[name].read_bytes(), f"unexpected embedded {name}")
        file.write_bytes(data)
    locks = {name: local_index.lock_for(image.nit_cli, files, names, target=target)
             for name, names in {**PROFILES, "catalog": ("fd", "hello", "jq", "ripgrep", "tree")}.items()}
    require(locks["profile"] == (base / "nit.lock").read_bytes() == recorded[b"profiles/1/nit.lock"],
            f"unexpected initial package selection for {target}")
    return locks


def read_profile(work, meta, target, locks):
    """Read only fixed input names. Never run or unpack guest binaries on the host."""
    folder, manifest = home_vm.read_layer(target, meta, profile=True)
    jq, = [line.split(b"\t")[2] + b"/bin/jq" for line in locks["report"].splitlines() if line.startswith(b"jq\t")]
    expected = {b"etc/nit/available.lock": locks["catalog"],
                b"bin/user-session": (root / "boot/user-profile/session").read_bytes()}
    for name in PROFILES:
        expected[f"etc/nixith/user/{name}.nith".encode()] = (root / f"configs/user/{name}.nith").read_bytes()
    protected = {b"etc/nit/" + name.encode() for name in local_index.FILES}
    protected.update((b"etc/nixith/user/services.nith", b"profiles/1/nit.lock"))
    found = {}
    executable = jq.removeprefix(b"/")
    with ExitStack() as stack:
        fd = home_vm.memory(stack, "nixith-policy", [(folder / "profile.cpio", manifest["layer"], 64 << 20)])
        data = stack.enter_context(mmap.mmap(fd, 0, access=mmap.ACCESS_READ))
        for name, mode, start, end in vm_diff.records(data, 0):
            if name is None:
                require(end == len(data), "unexpected extra layer")
                break
            require(name not in protected, f"overwritten boot input {name!r}")
            if name == executable:
                require(name not in found and mode == stat.S_IFREG | 0o755 and end - start >= 20,
                        "expected one native jq executable")
                header = data[start:start + 20]
                require(header[:6] == b"\x7fELF\x02\x01" and
                        int.from_bytes(header[18:20], "little") == (183 if target == arm.TARGET else 62),
                        f"wrong CPU for {jq!r}")
                found[name] = header
            elif name in expected:
                require(name not in found and stat.S_ISREG(mode) and not mode & 0o022 and
                        end - start == len(expected[name]) and data[start:end] == expected[name],
                        f"unexpected profile input {name!r}")
                found[name] = data[start:end]
    require(found.keys() == set(expected) | {executable}, "missing profile inputs")
    (work / "catalog.lock").write_bytes(found[b"etc/nit/available.lock"])
    for name in PROFILES:
        (work / f"{name}.nith").write_bytes(found[f"etc/nixith/user/{name}.nith".encode()])
    return jq


def verify(work, engine, base, target):
    meta = arm.validate(base, saved=True, user=True) if target == arm.TARGET else image.validate(base)
    require(meta.get("console_uid") == 1000 and meta["kernel"] == "7.4.0" and
            meta["system"] == dict(hostname="nixith-user", init="ninit", desktop="console"),
            f"expected a Linux 7.4.0 user session for {target}")
    locks = signed_inputs(work, base, meta, target)
    jq = read_profile(work, meta, target, locks)
    examples = {}
    for name in PROFILES:
        entry, export = work / f"{name}.nith", work / name
        image.run(image.nith, "profile", "--system", target, entry, export)
        selected = export / "profile.nith"
        token = b'packages "catalog.lock" "native"'
        require(entry.read_bytes().count(token) == 1 and selected.read_bytes() ==
                entry.read_bytes().replace(token, b'packages "catalog.lock" "' + target.encode() + b'"'),
                f"{name} must change only the native platform token")
        require((export / "catalog.lock").read_bytes() == locks["catalog"] and
                (export / "nit.lock").read_bytes() == locks[name], f"unexpected lock for {name}")
        folder = export / "services"
        plan, dispatch = (folder / "plan").read_bytes(), (folder / "dispatch").read_bytes()
        units = graph(plan)
        if name == "profile":
            require(plan == (work / "boot/plan").read_bytes() and
                    dispatch == (work / "boot/dispatch").read_bytes(), "base profile changed the boot graph")
        else:
            require(set(units) == {"boot", "worker", "report"} and
                    units["report"][0][-3:] == (jq.decode(), "-n", "6 * 7") and
                    units["report"][0][3] == "/home/demo/report.log", "incorrect report command or log")
        image.run(sys.executable, image.ninit / "ninit/verify.py", engine, folder / "plan")
        require((folder / "dispatch").read_bytes() == dispatch, f"{name}: dispatch mismatch")
        image.run(NINIT, "--check", folder)
        examples[name] = (selected, {"plan": plan}, units)
    rules = oracle.policy(engine, max(len(data[2]) for data in examples.values()))
    ordered = 0
    for a, b in product(examples, repeat=2):
        before, first, old = examples[a]
        after, second, new = examples[b]
        diff, steps = vm_diff.graph(first, second)
        ordered += oracle.check(old, new, rules, steps)
        require(not {"stop worker", "start worker"}.intersection(steps), "worker should survive each change")
        if a != b:
            require(("start report" if b == "report" else "stop report") in steps, "missing report transition")
        for verb, output in (("diff", diff), ("plan", steps)):
            require(output == image.run(image.nith, verb, before, after).splitlines(),
                    f"source and compiled {verb} mismatch for {a} -> {b}")
    print(f"PASS {target}: 2 personal plans, 4 Rattle transitions, {ordered} ordering checks, {jq.decode()}")
    return jq


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    os.umask(0o077)
    engine = os.environ.get("ENGINE") or "nixith-policy"
    paths = set()
    for target, base in BASES.items():
        with tempfile.TemporaryDirectory(prefix="user policy ") as tmp:
            paths.add(verify(Path(tmp).resolve(), engine, base, target))
    require(len(paths) == len(BASES), "expected independent jq store paths for the two architectures")
