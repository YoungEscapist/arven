#!/usr/bin/env python3
"""Compare the local offline plan with a live personal ninit session on both guest CPUs."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

from vm_home import guest, require, root, snapshot
from vm_profile_tools import sha
from vm_user_packages import lines, services


def predict(archive, *options):
    output = sp.check_output([sys.executable, "-B", root / "nixith-vm", "requests", "--archive", archive, *options],
                             timeout=60, stdin=sp.DEVNULL, text=True)
    predicted = {}
    section = None
    for line in output.splitlines():
        if line in ("x86_64-linux", "aarch64-linux"):
            section = predicted[line.removesuffix("-linux")] = []
        elif line.startswith("  "):
            section.append(line.strip())
    require(set(predicted) == {"x86_64", "aarch64"}, output)
    return predicted


def exercise(archive, work):
    draft, store = work / "personal.nith", work / "snapshots"
    # Change an existing worker, add two packages and start a new one-shot.
    template = (root / "configs/user/tools.nith").read_bytes()
    draft.write_bytes(template.replace(b'"86400"', b'"43200"'))
    draft.chmod(0o600)
    original, bundle = sha(draft), sha(archive)
    expected = predict(archive, "--config", draft)
    require(not store.exists(), "unexpected home store")
    for arch, native in (("x86_64", b"x86-64"), ("aarch64", b"ARM aarch64")):
        first = arch == "x86_64"
        if not first:
            restored = predict(archive, "--home", store, "--restore", "1")
            require(restored == expected and saved == snapshot(store), "saved profile plan changed")
        with guest(store, arch, hosted=archive, config=draft if first else None) as check:
            require(original.encode() in check("busybox sha256sum profile.nith"), "draft changed")
            check("! command -v file && ! command -v which && test ! -f report.log")
            before = services(check)
            check("svc snapshot >/tmp/svc && nit list >/tmp/programs")
            online = lines(check, "nixith plan")
            require(sum(line.startswith("revision ") for line in online) == 1, online)
            actual = [line for line in online if not line.startswith("revision ")]
            predicted = expected[arch]
            normalized = [" ".join(line.split()[:2]) if line.startswith("+ ") else line for line in predicted]
            require(normalized == actual, (normalized, actual))
            require({"stop worker", "start worker", "start report", "rescan", "+ file", "+ which"} <= set(actual),
                    actual)
            check("svc snapshot | busybox cmp /tmp/svc - && nit list | busybox cmp /tmp/programs -")
            check("test ! -f report.log && ! command -v file")
            if first:
                check("home save")
            check("nixith apply", timeout=180)
            require(services(check, report=True) != before, "the changed worker was not replaced")
            versions = dict(row.split("\t")[:2] for row in lines(check, "nit list"))
            for name in ("file", "which"):
                require(f"+ {name} {versions[name]}" in predicted, (predicted, versions))
            require(native in check("cat report.log"), native)
            check("nixith rollback", timeout=180)
            check("! command -v file && ! command -v which")
            services(check)
        require(sha(draft) == original and sha(archive) == bundle, "changed an input")
        if first:
            saved = snapshot(store)
        else:
            require(saved == snapshot(store), "unexpected home write")
        print(f"PASS {arch} offline predictions match live plan, package versions, service actions and rollback")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="plan and run ") as tmp:
        exercise(opt.archive.absolute(), Path(tmp).resolve())
