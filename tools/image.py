#!/usr/bin/env python3
"""Build a diskless NixithOS test generation from Nith and a verified local cache."""
import argparse
import ctypes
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

if __package__:
    from . import local_index, personal
else:
    import local_index
    import personal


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


def bootstrap(root, manager, version, *, live, joint):
    for name in ("bin", "root", "run", "dev", "proc", "sys", "tmp", "lib/nixith"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "root").chmod(0o700)
    busybox = Path(env["BUSYBOX"])
    if "statically linked" not in run("file", "-L", busybox):
        raise ValueError("BUSYBOX must be a static executable")
    shutil.copy(busybox, root / "bin/busybox")
    for name in ("sh", "cat", "ls", "id", "false", "uname", "ip", "tty", "ps", "hostname"):
        (root / "bin" / name).symlink_to("busybox")
    boot = source / "boot"
    startup = boot / ("start-live" if live else "start")
    prepare = b"busybox mkdir -m 700 /run/nixith-system\n" if joint else b""
    (root / "init").write_bytes((boot / "init").read_bytes() + prepare + startup.read_bytes())
    (root / "init").chmod(0o755)
    for name in ("svc", "off", "final", "network", "dhcp"):
        shutil.copy(boot / name, root / "bin" / name)
    if joint:
        client = Path(env.get("NIXITH_CLIENT", source / "build/nixith-system"))
        trusted_program(root, client, "bin/nixith")
    elif live:
        shutil.copy(boot / "live", root / "bin/live")
    # The VM can do DHCP without the extra link negotiation of an emulated
    # e1000. Keep drivers out of the boot target and load only on request.
    drivers = ("drivers/virtio/virtio_ring", "drivers/virtio/virtio",
               "drivers/virtio/virtio_pci_modern_dev", "drivers/virtio/virtio_pci_legacy_dev",
               "drivers/virtio/virtio_pci", "lib/dim/dimlib", "net/core/failover", "drivers/net/net_failover",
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
    # Keep both tools usable with only the files in the guest. The selected
    # packages stay in their own layer and are never passed to ldd.
    trusted_program(root, nit_cli, "bin/nit")
    trusted_program(root, nith, "bin/nith")
    for library in (root / "lib/nixith").glob("libsodium.so.*"):
        run("patchelf", "--set-rpath", "/lib/nixith", library)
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


def catalogue(lock):
    registered = local_index.lookup(source, nit, lock)
    if registered is not None:
        return registered
    return {
        "index.tsv": Path(env.get("NIT_INDEX", nit / "catalog/small.tsv")),
        "index.pub": Path(env.get("NIT_PUBKEY", nit / "tests/fixtures/demo.pub")),
        "index.sig": Path(env.get("NIT_SIGNATURE", nit / "tests/fixtures/demo.sig")),
    }


def downloaded_metadata():
    return Path(env.get("NIT_METADATA_CACHE", source / "build/narinfo"))


def selection(lock, work):
    """Use the same signed catalogue and local metadata for closure and installation."""
    local_index.lock_id(lock)
    rows = lock.read_text().splitlines()
    header = rows[0].split("\t") if rows else []
    packages = [row.split("\t") for row in rows[1:]]
    if (len(header) != 6 or header[:2] != ["nit-lock-v1", "nit-index-v1"]
            or not packages or header[5] != str(len(packages))
            or any(len(row) != 3 or not row[0] or row[0].startswith("-") for row in packages)):
        raise ValueError(f"invalid lock file: {lock}")
    platform = header[3]
    if platform != "x86_64-linux":
        raise ValueError("console boot only supports x86_64-linux")
    attrs = [row[0] for row in packages]
    if "METADATA" in env:
        metadata = Path(env["METADATA"])
    else:
        metadata = work / "metadata"
        metadata.mkdir()
        cache = downloaded_metadata()
        if os.path.lexists(cache):
            info = cache.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise ValueError(f"expected a user-owned metadata directory: {cache}")
        for directory in (nit / "tests/fixtures/ripgrep", source / "configs/console/metadata", cache):
            for item in directory.glob("*.narinfo"):
                info = item.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                    raise ValueError(f"invalid metadata file: {item}")
                with (metadata / item.name).open("xb") as dst:
                    dst.write(item.read_bytes())
    index = catalogue(lock)
    return ["--metadata", metadata, "--lock", lock, "--index", index["index.tsv"],
            "--key", index["index.pub"], "--signature", index["index.sig"],
            "--system", platform, *attrs]


def install(lock, root):
    archives = Path(env.get("ARCHIVES", nit / "target/archives"))
    run(nit_cli, "install", "--root", root, "--archives", archives,
        *selection(lock, root.parent))


def include_catalogue(packages, lock):
    directory = packages / "etc/nit"
    directory.mkdir(parents=True)
    for name, path in catalogue(lock).items():
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"expected regular catalogue input: {path}")
        shutil.copyfile(path, directory / name)
    # Check the copied inputs and the same lock used to resolve the graph.
    run(nit_cli, "list", "--config", directory, "--lock", lock)


def check_personal(entry, export, *, work):
    """Keep the bundled console and package check available in the private VM."""
    settings = (export / "settings").read_text().splitlines()
    if "init\tninit" not in settings or "desktop\tconsole" not in settings:
        raise ValueError("preview system needs init = ninit and desktop = console")
    if set(p.name for p in (export / "etc").iterdir()) != {*personal.ETC, "hostname"}:
        raise ValueError("preview system needs the five etc files from nixith-vm init")
    if b"ID=nixith" not in (export / "etc/os-release").read_bytes().split(b"\n"):
        raise ValueError("the boot check needs ID=nixith in etc/os-release")
    if (export / "services/plan").stat().st_size > personal.MAX:
        raise ValueError("the service plan exceeds the client's 2 MiB limit")
    profiles = source / "configs/console"
    transitions = run(nith, "plan", profiles / "ninit.nith", entry).splitlines()
    if {"stop console", "stop verify-package"}.intersection(transitions):
        raise ValueError("keep the console and verify-package services in the boot target")
    # The offline medium must use exactly this previously checked selection.
    # Check all pins, even entries not used in the boot selection.
    full = entry.parent / "catalog.lock"
    include_catalogue(work / "signed", full)
    allowed = work / "available"
    # Explicit NIT_* paths can supply either a bundled or an extended index.
    # Only the bundled one needs tools.nith to exclude the bootstrap BusyBox.
    if local_index.lock_id(full) == local_index.lock_id(profiles / "catalog.lock"):
        run(nith, "system", profiles / "tools.nith", allowed)
    else:
        allowed.mkdir()
        shutil.copyfile(full, allowed / "nit.lock")
    rows = (export / "nit.lock").read_text().splitlines()
    pool = (allowed / "nit.lock").read_text().splitlines()
    if rows[0].rsplit("\t", 1)[0] != pool[0].rsplit("\t", 1)[0] or not set(rows[1:]).issubset(pool[1:]):
        raise ValueError("boot packages must be available on the offline medium")


def demo_project(entry, export, work, desktop, *, custom=False):
    """Include a public example or an explicitly staged personal system project."""
    public = source / "configs/console"
    if custom:
        public = entry.parent
    elif (entry.absolute().parent != public or entry.name not in
            {"ninit.nith", "apps.nith", "dinit.nith", "iwc.nith", "dwr-rattle.nith", "tools.nith",
             "system.nith", "report.nith"}):
        return
    relative = Path("etc/nixith/source")
    project = work / "project"
    project.mkdir()
    files = ("services.nith",) if desktop == "console" else ("services.nith", "desktop.nith")
    if entry.name in ("system.nith", "report.nith"):
        files = ("report.nith",) if entry.name == "system.nith" and not custom else ()
    for path in (entry, *(public / name for name in files)):
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"expected regular demo source: {path}")
    # Normalize only the example lock filename. This keeps the graph layer
    # identical when changing the package selection from ninit to apps.
    text = entry.read_bytes()
    if not custom:
        text = text.replace(b'packages "apps.lock"', b'packages "nit.lock"')
    (project / "system.nith").write_bytes(text)
    for name in files:
        shutil.copyfile(public / name, project / name)
    shutil.copyfile(export / "nit.lock", project / "nit.lock")
    if custom or b'"catalog.lock"' in text:
        # Preserve the larger, pinned catalogue so a guest can edit its list.
        # Check the full catalogue separately from this run's smaller lock.
        available = public / "catalog.lock"
        if not stat.S_ISREG(available.lstat().st_mode):
            raise ValueError(f"expected regular catalogue lock: {available}")
        shutil.copyfile(available, project / "catalog.lock")
        run(nit_cli, "list", "--config", work / "packages/etc/nit",
            "--lock", project / "catalog.lock")
    (project / "etc").mkdir()
    for name in personal.ETC:
        shutil.copyfile(export / "etc" / name, project / "etc" / name)
    # A guest can reproduce settings, etc, the locked paths and service plan.
    # Reject the assembly if the example differs from its actual export.
    reproduced = work / "reproduced"
    run(nith, "system", project / "system.nith", reproduced)

    def contents(root):
        return {p.relative_to(root): (os.readlink(p) if p.is_symlink() else sha(p))
                for p in root.rglob("*") if p.is_symlink() or p.is_file()}

    if contents(export) != contents(reproduced):
        raise ValueError("the bundled Nith example does not reproduce this profile")
    for part in ("services", "packages", "etc"):
        (work / part / relative).mkdir(parents=True)
    for name in ("nit.lock", "catalog.lock"):
        if (project / name).exists():
            (project / name).rename(work / "packages" / relative / name)
    (project / "etc").rename(work / "etc" / relative / "etc")
    for name in ("system.nith", *files):
        (project / name).rename(work / "services" / relative / name)


def save_object(path, cache):
    digest = sha(path)
    blob = cache / digest
    if blob.exists() or blob.is_symlink():
        if not stat.S_ISREG(blob.lstat().st_mode) or sha(blob) != digest:
            raise ValueError(f"invalid cache object {digest}")
        return digest
    # Never hard link an input (in particular the host kernel). Unlink the
    # temporary name even on a short copy or a full filesystem.
    with tempfile.NamedTemporaryFile(dir=cache) as out:
        with path.open("rb") as stream:
            shutil.copyfileobj(stream, out)
        out.flush()
        os.fchmod(out.fileno(), 0o444)
        if sha(Path(out.name)) != digest:
            raise ValueError(f"object changed while caching {path}")
        try:
            os.link(out.name, blob)
        except FileExistsError:
            pass
    if not stat.S_ISREG(blob.lstat().st_mode) or sha(blob) != digest:
        raise ValueError(f"invalid cache object {digest}")
    return digest


def validate(directory):
    """Check a local generation before passing any paths to QEMU or GRUB."""
    if not stat.S_ISDIR(directory.lstat().st_mode):
        raise ValueError(f"expected a generation directory: {directory}")
    for name in ("generation.json", "bzImage", "initrd", "nit.lock"):
        info = (directory / name).lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"expected a regular generation file: {name}")
        if name == "generation.json" and info.st_size > 65536:
            raise ValueError("generation manifest too large")
    meta = json.loads((directory / "generation.json").read_bytes())
    if not isinstance(meta, dict) or meta.get("format") != "nixith-generation-1":
        raise ValueError("unknown generation format")
    system = meta.get("system")
    objects = meta.get("objects")
    if (not isinstance(objects, dict) or set(objects) != set(component_names)
            or not isinstance(system, dict)
            or system.get("init") not in ("ninit", "dinit")
            or system.get("desktop") not in ("console", "iwc", "dwr-rattle")
            or not isinstance(system.get("hostname"), str)
            or not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", system["hostname"])):
        raise ValueError("malformed generation metadata")
    if any(not isinstance(d, str) or not re.fullmatch("[a-f0-9]{64}", d)
           for d in (*objects.values(), meta.get("initrd"), meta.get("lock"))):
        raise ValueError("invalid generation digest")
    if kernel_version(directory / "bzImage") != meta.get("kernel"):
        raise ValueError("generation does not match the Linux 7.4 kernel")
    for name, digest in (("bzImage", objects["kernel"]),
                         ("initrd", meta["initrd"]), ("nit.lock", meta["lock"])):
        if sha(directory / name) != digest:
            raise ValueError(f"generation hash mismatch: {directory / name}")
    return meta


def publish(stage, output):
    # A concurrent creator may already have reserved an empty directory.
    # Linux RENAME_NOREPLACE refuses even that case, unlike Path.rename.
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                       ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    at_fdcwd, noreplace = -100, 1
    if rename(at_fdcwd, os.fsencode(stage), at_fdcwd, os.fsencode(output), noreplace):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), output)


def offline_medium(work, *, joint):
    """Bundle the signed tools closure in a private guest profile. No host store paths are touched."""
    packages = work / "packages"
    root = packages / "var/lib/nit"
    root.mkdir(mode=0o700, parents=True)
    media = root / ".nit-offline"
    (packages / "etc/nit").rename(media)
    (packages / "etc/nit").symlink_to("/var/lib/nit/.nit-offline")
    for item in ("nix", "profiles", "profile", ".nit-image", ".nit-origin.lock"):
        (packages / item).rename(root / item)
    for name in ("nix", "profile"):
        (packages / name).symlink_to("/var/lib/nit/" + name)

    pool = work / "pool"
    pool.mkdir()
    allowed = work / "available"
    if not allowed.exists():
        run(nith, "system", source / "configs/console/tools.nith", allowed)
    lock = media / "available.lock"
    shutil.copyfile(allowed / "nit.lock", lock)
    args = selection(lock, pool)
    metadata = media / "metadata"
    archives = media / "archives"
    metadata.mkdir()
    (archives / "nar").mkdir(parents=True)
    cache = Path(env.get("ARCHIVES", nit / "target/archives"))
    base = set((root / "profiles/1/paths").read_text().splitlines())
    needed = set()
    for row in run(nit_cli, "closure", *args).splitlines():
        path, _, _, codec, url, _ = row.split("\t")
        if path not in base:
            needed.add(url)
        key = Path(path).name.split("-", 1)[0]
        if (codec != "zstd" or not re.fullmatch(r"[0-9abcdfghijklmnpqrsvwxyz]{32}", key)
                or not re.fullmatch(r"nar/[01][0-9abcdfghijklmnpqrsvwxyz]{51}\.nar\.zst", url)):
            raise ValueError("unexpected offline medium input")
        record = key + ".narinfo"
        for src, dst, limit in ((Path(args[1]) / record, metadata / record, 65536),
                                (cache / url, archives / url, 128 * 1024 * 1024)):
            info = src.lstat()
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
                raise ValueError(f"invalid offline medium file: {src}")
            shutil.copyfile(src, dst)
    # Verify the exact copies destined for this guest before publishing any image.
    run(nit_cli, "install", "--root", pool / "verified", "--archives", archives,
        "--metadata", metadata, "--lock", lock, "--index", media / "index.tsv",
        "--key", media / "index.pub", "--signature", media / "index.sig",
        "--system", "x86_64-linux", *args[args.index("--system") + 2:])
    rows = (pool / "verified/.nit-image").read_text().splitlines()[1:]
    if any(row.split("\t")[1] != "dir" for row in rows):
        raise ValueError("offline VM requires directory store objects")
    for archive in (archives / "nar").iterdir():
        if archive.relative_to(archives).as_posix() not in needed:
            archive.unlink()
    run_env = {**env, "NIT_OFFLINE_ROOT": str(root.absolute())}
    sp.run([nit_cli, "verify"], check=True, env=run_env, stdout=sp.DEVNULL, timeout=30)
    with (work / "desktop/bin/interactive").open("a") as out:
        if joint:
            (media / "managed").touch()
            out.write("\n" + (source / "boot/system").read_text())
        else:
            out.write("\n" + (source / "boot/packages").read_text())


def guest_executable(command, files, links):
    """Check a service program using only the archive's names, modes and link texts."""
    store = "/nix/store"
    if not command.startswith(store + "/"):
        mode = files.get(command, 0)
        return stat.S_ISREG(mode) and bool(mode & 0o111)

    if len(os.fsencode(command)) >= 4096 or not all(
            stat.S_ISDIR(files.get(p, 0)) for p in ("/nix", store)):
        return False
    pending = command[len(store) + 1:].split("/")
    if any(part in ("", ".", "..") for part in pending):
        return False
    pending.reverse()
    parent = store
    hops = 0
    while pending:
        # Expand intermediate links before handling "..". A lexical normpath
        # would skip missing directories and collapse steps in the wrong tree.
        part = pending.pop()
        if part in ("", "."):
            continue
        if part == "..":
            if parent == store:
                return False
            parent = parent.rsplit("/", 1)[0]
            continue
        name = parent + "/" + part
        mode = files.get(name, 0)
        if stat.S_ISDIR(mode):
            parent = name
        elif stat.S_ISLNK(mode):
            hops += 1
            target = links.get(name)
            if hops > 40 or not target or "\0" in target:
                return False
            if target.startswith("/"):
                if target != store and not target.startswith(store + "/"):
                    return False
                parent = store
                target = target[len(store) + 1:]
            expanded = "/".join([parent, target, *reversed(pending)])
            if len(os.fsencode(expanded)) >= 4096:
                return False
            pending.extend(reversed(target.split("/")))
        else:
            return not pending and stat.S_ISREG(mode) and bool(mode & 0o111)
    return False


def assemble(entry, work, result, cache, *, live, offline, custom):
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
    joint = live and offline
    if custom:
        if not joint or entry.name != "system.nith":
            raise ValueError("personal snapshots require the combined system mode")
        check_personal(entry, export, work=work)
    elif live or offline:
        allowed = {"apps.nith", "ninit.nith"}
        if joint:
            allowed = {"system.nith"}
        elif live:
            allowed.add("tools.nith")
        if (manager != "ninit" or config["desktop"] != "console" or entry.name not in allowed
                or entry.absolute().parent != source / "configs/console"):
            raise ValueError("expected a bundled ninit console profile for this guest mode")
    install(export / "nit.lock", work / "packages")
    include_catalogue(work / "packages", export / "nit.lock")
    bootstrap(work / "boot", manager, version, live=live, joint=joint)
    (work / "desktop/bin").mkdir(parents=True)
    for item in ("console", "interactive"):
        shutil.copy(source / "boot" / item, work / "desktop/bin" / item)
    if live and not joint:
        with (work / "desktop/bin/interactive").open("a") as out:
            out.write("\necho 'Live Nith VM (RAM only). Try: live plan demo, live apply demo, live rollback. Help: live'\n")
    if config["desktop"] != "console":
        import importlib.util
        spec = importlib.util.spec_from_file_location("desktop_build", source / "desktop/build.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.bundle(config["desktop"], work / "desktop", source, trusted_program, run)
    (work / "services/etc/nixith").mkdir(parents=True)
    (work / "services/etc/nixith/init").write_text(manager + "\n")
    services = work / "services/etc/nixith/services"
    demo_project(entry, export, work, config["desktop"], custom=custom)
    (export / "services").rename(services)
    if manager == "ninit":
        run(ninit / "build/ninit", "--check", services)
    etc = work / "etc/etc"
    etc.mkdir(parents=True, exist_ok=True)
    for path in (export / "etc").iterdir():
        path.rename(etc / path.name)
    # Check against archive entries, never resolve absolute symlinks on the host.
    files, links = {}, {}
    for part in parts:
        for path in (work / part).rglob("*"):
            name = "/" + path.relative_to(work / part).as_posix()
            kind = path.lstat().st_mode
            if name in files and not (stat.S_ISDIR(kind) and stat.S_ISDIR(files[name])):
                raise ValueError(f"component path collision: {name}")
            files[name] = kind
            if stat.S_ISLNK(kind) and name.startswith("/nix/store/"):
                links[name] = os.readlink(path)
    for cmd in commands:
        if not guest_executable(cmd, files, links):
            raise ValueError(f"missing regular executable in guest: {cmd}")
    if offline:
        offline_medium(work, joint=joint)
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


def build(entry, output, cache, *, quiet=False, live=False, offline=False, custom=False):
    old = os.umask(0o022)
    try:
        result = _build(entry, output, cache, live=live, offline=offline, custom=custom)
        if not quiet:
            print(f"{output}: Linux {result['kernel']} {result['system']['init']}"
                  f" initrd {result['initrd']}")
        return result
    finally:
        os.umask(old)


def _build(entry, output, cache, *, live, offline, custom):
    if output.is_symlink() or output.exists():
        raise ValueError(f"choose a new generation directory: {output}")
    if cache.resolve().is_relative_to(output.resolve()):
        raise ValueError("the cache must be outside the new generation")
    output.parent.mkdir(exist_ok=True, parents=True)
    cache.mkdir(mode=0o700, exist_ok=True, parents=True)
    info = cache.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("use an owned cache directory without group or public write access")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        stage = work / "generation"
        manifest = assemble(entry, work, stage, cache, live=live, offline=offline, custom=custom)
        validate(stage)
        publish(stage, output)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entry", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=source / "build/objects")
    args = parser.parse_args()
    build(args.entry, args.output, args.cache)
