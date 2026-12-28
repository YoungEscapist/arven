#!/usr/bin/env python3
"""Check reproducibility, the embedded project and exclusive demo publication."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import vm_diff  # noqa: E402
import vm_runtime  # noqa: E402


def require(ok, why):
    if not ok:
        raise AssertionError(why)


def exercise(work, bundle):
    builder = root / "tools/make_demo.py"
    second = work / "вторая копия.pyz"
    env = {**os.environ, "NIXITH_CATALOGS": str(work / "absent"), "TMPDIR": str(work)}
    command = [sys.executable, builder, second]
    sp.run(command, cwd=work, env=env, umask=0o077, timeout=180, check=True)
    require(vm_runtime.sha(bundle) == vm_runtime.sha(second), "different demo bytes")
    info = second.stat()
    require(stat.S_IMODE(info.st_mode) == 0o700, "incorrect demo permissions")
    result = sp.run(command, cwd=work, env=env, capture_output=True, timeout=15)
    require(result.returncode and b"choose a new demo" in result.stderr
            and second.stat().st_ctime_ns == info.st_ctime_ns, "replaced a completed demo")
    second.unlink()
    second.symlink_to(work / "not-present")
    result = sp.run(command, cwd=work, env=env, capture_output=True, timeout=15)
    require(result.returncode and second.is_symlink() and list(work.iterdir()) == [second],
            "did not preserve the output symlink")

    with zipfile.ZipFile(bundle) as archive:
        lock = archive.read("nit.lock")
        ram = archive.read("initrd")
        manifest = archive.read("generation.json")
    vm_diff.read_layers(ram, json.loads(manifest)["objects"])
    seen = set()
    offset = 0
    prefix = b"etc/nixith/source/"
    for part in vm_runtime.parts:
        for name, mode, start, end in vm_diff.records(ram, offset):
            if name is None:
                offset = end
                break
            if name.startswith(prefix) and not stat.S_ISDIR(mode):
                item = name[len(prefix):].decode()
                require(item not in seen and stat.S_ISREG(mode), f"unexpected source in {part}")
                seen.add(item)
                expected = lock if item == "nit.lock" else sp.check_output(
                    ["git", "-C", root, "show", "HEAD:configs/console/" + item], timeout=15)
                require(expected == ram[start:end], f"uncommitted source {item}")
    require(seen == {"system.nith", "report.nith", "catalog.lock", "nit.lock", "etc/passwd",
                     "etc/group", "etc/hosts", "etc/motd", "etc/os-release"}, seen)
    print("PASS matching demo bytes, all five layers, committed examples only, exclusive output")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp).resolve(), args.bundle)
