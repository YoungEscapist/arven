#!/usr/bin/env python3
"""Build a single offline Python executable containing the committed system demo."""
import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

from launcher import local_tools, root
import vm_runtime


def templates(target, *, native_arm=False, user=False):
    """Use only the committed boot scripts and examples, never a personal working copy."""
    def git(*args):
        return sp.check_output(["git", "-C", root, *args], timeout=30)

    extra = ("configs/arm64",) if native_arm else ()
    if user:
        extra += ("configs/user",)
    tree = git("ls-tree", "-r", "-z", "HEAD", "--", "boot", "configs/console", *extra)
    for record in tree.split(b"\0"):
        if not record:
            continue
        description, path = record.split(b"\t", 1)
        mode, kind, blob = description.split()
        name = Path(os.fsdecode(path))
        if (kind != b"blob" or mode not in (b"100644", b"100755")
                or name.is_absolute() or ".." in name.parts):
            raise ValueError(f"unexpected demo template: {name}")
        out = target / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(git("cat-file", "blob", blob.decode("ascii")))
        out.chmod(int(mode, 8) & 0o777)


def write(archive, name, path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"expected regular demo input: {name}")
    info = zipfile.ZipInfo(name)  # fixed timestamp, no host path or owner
    info.external_attr = (stat.S_IFREG | 0o444) << 16
    info.compress_type = zipfile.ZIP_STORED if Path(name).name == "bzImage" else zipfile.ZIP_DEFLATED
    with path.open("rb") as src, archive.open(info, "w") as dst:
        shutil.copyfileobj(src, dst, 1 << 20)


def pack(generation, path):
    vm_runtime.validate(generation)
    with path.open("xb") as file:
        file.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(file, "w") as archive:
            write(archive, "__main__.py", root / "tools/portable.py")
            write(archive, "vm_runtime.py", root / "tools/vm_runtime.py")
            for name in ("generation.json", "nit.lock", "bzImage", "initrd"):
                write(archive, name, generation / name)
        file.flush()
        os.fchmod(file.fileno(), 0o700)
        os.fsync(file.fileno())


def build(output, *, arm64=False):
    if os.path.lexists(output):
        raise ValueError(f"choose a new demo filename: {output}")
    local_tools()
    if not os.environ.get("BUSYBOX"):
        raise ValueError("set BUSYBOX to a static x86_64 executable")
    nit = Path(os.environ.get("NIT_TREE", root.parent / "nit-next"))
    os.environ.setdefault("NIT_METADATA_CACHE", str(root / "build/narinfo"))
    if arm64:
        os.environ.setdefault("NIT", str(nit / "target/cross-cli/release/nit"))
        os.environ.setdefault("NIXITH_CATALOGS", str(root / "build/catalogs"))
        if not os.access(os.environ["NIT"], os.X_OK):
            raise ValueError("prepare the cross client with make nit-cross")
    else:
        os.environ["NIT"] = os.environ.get("NIT_OFFLINE", str(nit / "target/offline/release/nit"))
        os.environ["NIXITH_CLIENT"] = str(root / "build/nixith-system")
        for name in ("NIT", "NIXITH_CLIENT"):
            if not os.access(os.environ[name], os.X_OK):
                raise ValueError("prepare the clients with make nit-offline system-client")
    import image

    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp).absolute()
        fixed, generation = work / "templates", work / "generation"
        templates(fixed)
        image.source = fixed
        if arm64:
            import cross
            entry, lock = cross.prepare(work, fetch=False)
            image.build(entry, generation, work / "objects", quiet=True, arm64_lock=lock)
        else:
            image.build(fixed / "configs/console/system.nith", generation, work / "objects",
                        quiet=True, live=True, offline=True)
        candidate = work / "demo.pyz"
        pack(generation, candidate)
        sp.run([sys.executable, "-I", candidate, "--check"], cwd=work, timeout=30, check=True)
        checksum = vm_runtime.sha(candidate)
        image.publish(candidate, output)
        print(f"{checksum}  {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="a new .pyz filename in an existing directory")
    parser.add_argument("--cross", action="store_true", help="bundle the ARM64 example instead of the Nith system")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    try:
        build(args.output, arm64=args.cross)
    except (ValueError, RuntimeError, OSError, sp.SubprocessError) as error:
        sys.exit(f"make-demo: {error}")
