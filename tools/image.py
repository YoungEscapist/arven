#!/usr/bin/env python3
"""Build a diskless NixithOS test generation from Nith and a verified local cache."""
import argparse
import hashlib
import json
import lzma
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess as sp
import tempfile


source = Path(__file__).resolve().parents[1]
env = os.environ
ninit = Path(env.get("NINIT_TREE", source.parent / "ninit-next"))
nit = Path(env.get("NIT_TREE", source.parent / "nit-next"))
nit_cli = Path(env.get("NIT", nit / "target/release/nit"))
nith = Path(env.get("NITH", ninit / "build/nith"))
kernel = Path(env.get("KERNEL", "/run/current-system/kernel"))
modules = Path(env.get("MODULES", "/run/current-system/kernel-modules/lib/modules"))
parts = ("packages", "boot", "services", "etc", "desktop")
component_names = parts + ("kernel",)


def run(*cmd):
    return sp.check_output(cmd, timeout=90, env={**env, "LC_ALL": "C"}, text=True)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def kernel_version(path):
    # The boot protocol puts a relative offset to the version at 0x20e.
    with path.open("rb") as stream:
        block = stream.read(0x10000)
    if block[0x202:0x206] != b"HdrS":
        raise ValueError("expected an x86 Linux bzImage")
    where = 0x200 + struct.unpack_from("<H", block, 0x20e)[0]
    version = block[where:where + 128].split(b" ", 1)[0].decode("ascii")
    if not re.fullmatch(r"7\.4\.[0-9]+(?:[-+][A-Za-z0-9._+-]+)?", version):
        raise ValueError(f"this prototype uses Linux 7.4 only, got {version!r}")
    return version


def cpio(root, dst):
    """Emit deterministic newc records. Never follow links from package contents."""
    with dst.open("xb") as out:
        def pad(n):
            out.write(bytes(-out.tell() % n))

        def record(inode, name, mode, size):
            if not 0 <= size <= 0xffffffff:
                raise ValueError("newc file too large")
            fields = (inode, mode, 0, 0, 2 if stat.S_ISDIR(mode) else 1, 0, size,
                      0, 0, 0, 0, len(name) + 1, 0)
            out.write(b"070701" + "".join(f"{n:08x}" for n in fields).encode())
            out.write(name + b"\0")
            pad(4)

        entries = sorted(root.rglob("*"), key=lambda p: os.fsencode(p.relative_to(root)))
        for inode, p in enumerate(entries, start=1):
            name = os.fsencode(p.relative_to(root))
            if name == b"TRAILER!!!" or len(name) >= 4096:
                raise ValueError(f"unsupported archive entry {name!r}")
            meta = p.lstat()
            if stat.S_ISREG(meta.st_mode):
                record(inode, name, meta.st_mode, meta.st_size)
                with p.open("rb") as stream:
                    shutil.copyfileobj(stream, out)
            elif stat.S_ISLNK(meta.st_mode):
                data = os.readlink(os.fsencode(p))
                record(inode, name, meta.st_mode, len(data))
                out.write(data)
            elif stat.S_ISDIR(meta.st_mode):
                record(inode, name, meta.st_mode, 0)
            else:
                raise ValueError(f"unexpected file type {p}")
            pad(4)
        record(0, b"TRAILER!!!", 0, 0)
        pad(512)


def trusted_program(root, binary, dest, runtime="nixith"):
    """Bundle a trusted local tool. Never run ldd/patchelf on installed NARs."""
    libs = root / "lib" / runtime
    libs.mkdir(exist_ok=True, parents=True)
    target = root / dest
    target.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(binary, target)
    target.chmod(0o755)
    interpreter = run("patchelf", "--print-interpreter", binary).strip()
    if Path(interpreter).name != "ld-linux-x86-64.so.2":
        raise ValueError(f"unexpected interpreter for {binary}")
    for line in run("ldd", binary).splitlines():
        entry = line.strip().split(" (0x", 1)[0].split(" => ")
        if entry[0].startswith("linux-vdso."):
            continue
        path, name = Path(entry[-1]), Path(entry[0]).name
        if not path.is_absolute() or not path.is_file() or name in ("", ".", ".."):
            raise ValueError(f"unresolved dependency: {line}")
        lib = libs / name
        if lib.exists() and sha(lib) != sha(path):
            raise ValueError(f"inconsistent runtime library {name}")
        if not lib.exists():
            shutil.copyfile(path, lib)
            lib.chmod(0o755)
    if not (libs / Path(interpreter).name).is_file():
        raise ValueError("missing interpreter")
    run("patchelf", "--set-interpreter", f"/lib/{runtime}/" + Path(interpreter).name,
        "--force-rpath", "--set-rpath", f"/lib/{runtime}", target)


def bootstrap(root, manager, version):
    for name in ("bin", "root", "run", "dev", "proc", "sys", "tmp", "lib/nixith"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "root").chmod(0o700)
    busybox = Path(env["BUSYBOX"])
    if "statically linked" not in run("file", "-L", busybox):
        raise ValueError("BUSYBOX must be a static executable")
    shutil.copy(busybox, root / "bin/busybox")
    for name in ("sh", "cat", "ls", "id", "false", "uname", "ip", "tty", "ps", "hostname"):
        (root / "bin" / name).symlink_to("busybox")
    for name in ("init", "svc", "off", "final", "network", "dhcp"):
        shutil.copy(source / "boot" / name, root / ("" if name == "init" else "bin") / name)
    # The VM can do DHCP without the extra link negotiation of an emulated
    # e1000. Keep drivers out of the boot target and load only on request.
    drivers = ("drivers/virtio/virtio_ring", "drivers/virtio/virtio",
               "drivers/virtio/virtio_pci_modern_dev", "drivers/virtio/virtio_pci_legacy_dev",
               "drivers/virtio/virtio_pci", "net/core/failover", "drivers/net/net_failover",
               "drivers/net/virtio_net", "net/packet/af_packet")
    base = modules / version
    builtin = set((base / "modules.builtin").read_text().splitlines())
    driver_list = []
    for path in drivers:
        name = f"kernel/{path}.ko"
        if name in builtin:
            continue
        raw = (base / name).read_bytes() if (base / name).is_file() else (
            lzma.decompress((base / (name + ".xz")).read_bytes()))
        if b"vermagic=" + version.encode() + b" " not in raw:
            raise ValueError(f"wrong network driver version: {path}")
        (root / "lib/nixith" / Path(name).name).write_bytes(raw)
        driver_list.append(Path(path).name + "\n")
    (root / "lib/nixith/net-drivers").write_text("".join(driver_list))
    if manager == "ninit":
        trusted_program(root, ninit / "build/ninit", "bin/ninit")
        (root / "bin/ninitctl").symlink_to("ninit")
    else:
        daemon = Path(shutil.which("dinit") or "/missing/dinit").resolve(strict=True)
        for name in ("dinit", "dinitctl", "dinit-check"):
            trusted_program(root, daemon.with_name(name), "bin/" + name)
        # This build of dinit execs its own absolute shutdown helper as PID 1.
        helper = daemon.with_name("shutdown")
        if os.fsencode(helper) + b"\0" not in daemon.read_bytes():
            raise ValueError("cannot identify the dinit shutdown helper")
        trusted_program(root, helper, helper.relative_to("/"))
        (root / "bin/shutdown").symlink_to(helper)
        (root / "lib/dinit").mkdir()
        shutil.copy(source / "boot/shutdown-hook", root / "lib/dinit/shutdown-hook")


def install(lock, root):
    rows = lock.read_text().splitlines()
    platform = rows[0].split("\t")[3]
    if platform != "x86_64-linux":
        raise ValueError("console boot only supports x86_64-linux")
    attrs = [row.split("\t")[0] for row in rows[1:]]
    if "METADATA" in env:
        metadata = Path(env["METADATA"])
    else:
        metadata = root.parent / "metadata"
        metadata.mkdir()
        for directory in (nit / "tests/fixtures/ripgrep", source / "configs/console/metadata"):
            for item in directory.glob("*.narinfo"):
                if not stat.S_ISREG(item.lstat().st_mode):
                    raise ValueError(f"invalid metadata file: {item}")
                with (metadata / item.name).open("xb") as dst:
                    dst.write(item.read_bytes())
    archives = Path(env.get("ARCHIVES", nit / "target/archives"))
    key = Path(env.get("NIT_PUBKEY", nit / "tests/fixtures/demo.pub"))
    signature = Path(env.get("NIT_SIGNATURE", nit / "tests/fixtures/demo.sig"))
    index = Path(env.get("NIT_INDEX", nit / "catalog/small.tsv"))
    run(nit_cli, "install", "--root", root, "--archives", archives, "--metadata",
        metadata, "--lock", lock, "--index", index, "--key", key, "--signature",
        signature, "--system", platform, *attrs)


def save_object(path, cache):
    digest = sha(path)
    blob = cache / digest
    if blob.exists() or blob.is_symlink():
        if not stat.S_ISREG(blob.lstat().st_mode) or sha(blob) != digest:
            raise ValueError(f"invalid cache object {digest}")
        return digest
    try:
        # Never hard link a user-supplied path (in particular the host kernel).
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as out:
            copy = Path(out.name)
            with path.open("rb") as stream:
                shutil.copyfileobj(stream, out)
        try:
            copy.chmod(0o444)
            os.link(copy, blob)
        finally:
            copy.unlink()
    except FileExistsError:
        pass
    if not stat.S_ISREG(blob.lstat().st_mode) or sha(blob) != digest:
        raise ValueError(f"invalid cache object {digest}")
    return digest


def assemble(entry, work, result, cache):
    version = kernel_version(kernel)
    export = work / "config"
    run(nith, "system", entry, export)
    config, commands = {}, []
    lines = (export / "settings").read_text().splitlines()
    if lines[0] != "nith-system-1":
        raise ValueError("unknown system export version")
    for line in lines[1:]:
        key, value = line.split("\t")
        if key == "exec":
            commands.append(value)
        else:
            config[key] = value
    manager = config["init"]
    if manager not in ("ninit", "dinit") or config["desktop"] not in ("console", "iwc", "dwr-rattle"):
        raise ValueError("unsupported system profile")
    install(export / "nit.lock", work / "packages")
    bootstrap(work / "boot", manager, version)
    (work / "desktop/bin").mkdir(parents=True)
    for item in ("console", "interactive"):
        shutil.copy(source / "boot" / item, work / "desktop/bin" / item)
    if config["desktop"] != "console":
        import importlib.util
        spec = importlib.util.spec_from_file_location("desktop_build", source / "desktop/build.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.bundle(config["desktop"], work / "desktop", source, trusted_program, run)
    (work / "services/etc/nixith").mkdir(parents=True)
    (work / "services/etc/nixith/init").write_text(manager + "\n")
    services = work / "services/etc/nixith/services"
    (export / "services").rename(services)
    if manager == "ninit":
        run(ninit / "build/ninit", "--check", services)
    (work / "etc").mkdir()
    (export / "etc").rename(work / "etc/etc")
    # Check against archive entries, never resolve absolute symlinks on the host.
    files = {}
    for part in parts:
        for path in (work / part).rglob("*"):
            name = "/" + path.relative_to(work / part).as_posix()
            kind = path.lstat().st_mode
            if name in files and not (stat.S_ISDIR(kind) and stat.S_ISDIR(files[name])):
                raise ValueError(f"component path collision: {name}")
            files[name] = kind
    for cmd in commands:
        mode = files.get(cmd, 0)
        if not stat.S_ISREG(mode) or not mode & 0o111:
            raise ValueError(f"missing regular executable in guest: {cmd}")
    objects = {"kernel": save_object(kernel, cache)}
    for part in parts:
        path = work / (part + ".cpio")
        cpio(work / part, path)
        objects[part] = save_object(path, cache)
    result.mkdir()
    with (result / "initrd").open("xb") as dst:
        for part in parts:
            with (cache / objects[part]).open("rb") as data:
                shutil.copyfileobj(data, dst)
    shutil.copyfile(cache / objects["kernel"], result / "bzImage")
    manifest = dict(format="nixith-generation-1", system=config, kernel=version,
                    objects=objects, initrd=sha(result / "initrd"),
                    lock=sha(export / "nit.lock"))
    (result / "generation.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    shutil.copyfile(export / "nit.lock", result / "nit.lock")
    return manifest


def build(entry, output, cache):
    os.umask(0o022)
    if output.is_symlink() or output.exists():
        raise ValueError(f"choose a new generation directory: {output}")
    output.parent.mkdir(exist_ok=True, parents=True)
    cache.mkdir(exist_ok=True, parents=True)
    if not stat.S_ISDIR(cache.lstat().st_mode):
        raise ValueError("expected a local cache directory")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        stage = work / "generation"
        manifest = assemble(entry, work, stage, cache)
        stage.rename(output)
    print(f"{output}: Linux {manifest['kernel']} {manifest['system']['init']}"
          f" initrd {manifest['initrd']}")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entry", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=source / "build/objects")
    args = parser.parse_args()
    build(args.entry, args.output, args.cache)
