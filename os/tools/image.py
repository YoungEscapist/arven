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
import subprocess as sp
import tempfile

if __package__:
    from . import local_index, personal
    from .vm_runtime import component_names, kernel_version, parts, sha, validate  # noqa: F401
else:
    import local_index
    import personal
    from vm_runtime import component_names, kernel_version, parts, sha, validate  # noqa: F401


publish = personal.publish
source = Path(__file__).resolve().parents[1]
env = os.environ
ninit = Path(env.get("NINIT_TREE", source.parent / "ninit-next"))
nit = Path(env.get("NIT_TREE", source.parent / "nit-next"))
nit_cli = Path(env.get("NIT", nit / "target/release/nit"))
ninit_bin = Path(env.get("NINIT_BIN", ninit / "build"))
nith = Path(env.get("NITH", ninit_bin / "nith"))
kernel = Path(env.get("KERNEL", "/run/current-system/kernel"))
modules = Path(env.get("MODULES", "/run/current-system/kernel-modules/lib/modules"))


def run(*cmd):
    return sp.check_output(cmd, timeout=90, env={**env, "LC_ALL": "C"}, text=True)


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


def early_userspace(root, busybox, *, joint, exporting, network=True):
    for name in ("bin", "root", "run", "dev", "proc", "sys", "tmp", "lib/nixith"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "root").chmod(0o700)
    if "statically linked" not in run("file", "-L", busybox):
        raise ValueError("BUSYBOX must be a static executable")
    shutil.copy(busybox, root / "bin/busybox")
    for name in ("sh", "cat", "ls", "id", "false", "uname", "ip", "tty", "ps", "hostname"):
        (root / "bin" / name).symlink_to("busybox")
    boot = source / "boot"
    prepare = b"busybox mkdir -m 700 /run/nixith-system\n" if joint else b""
    if exporting:
        prepare += (boot / "export-init").read_bytes()
    (root / "init").write_bytes((boot / "init").read_bytes() + prepare)
    (root / "init").chmod(0o755)
    helpers = ("network", "dhcp") if network else ()
    for name in ("svc", "off", "final", *helpers):
        shutil.copy(boot / name, root / "bin" / name)
    if exporting:
        with (root / "bin/final").open("ab") as out:
            out.write((boot / "export-final").read_bytes())


def finish_init(work, *, live, optional_bytes=0):
    """Finish the guest-only /init after the offline package graph is verified."""
    boot = source / "boot"
    startup = boot / ("start-live" if live else "start")
    with (work / "boot/init").open("ab") as out:
        if optional_bytes:
            if not isinstance(optional_bytes, int) or not 0 < optional_bytes <= 1 << 30:
                raise ValueError("invalid guest offline package size")
            out.write(f"nit_optional_kib={(optional_bytes + 1023) // 1024}\n".encode("ascii"))
            out.write((boot / "nit-space").read_bytes())
        out.write(startup.read_bytes())


def drivers(root, version, *, user, exporting):
    # The VM can do DHCP without the extra link negotiation of an emulated
    # e1000. Keep drivers out of the boot target and load only on request.
    virtio = ("drivers/virtio/virtio_ring", "drivers/virtio/virtio",
              "drivers/virtio/virtio_pci_modern_dev", "drivers/virtio/virtio_pci_legacy_dev",
              "drivers/virtio/virtio_pci")
    network = (*virtio, "lib/dim/dimlib", "net/core/failover", "drivers/net/net_failover",
               "drivers/net/virtio_net", "net/packet/af_packet")
    if user:
        network = ()
    transfer = (*virtio, "drivers/char/virtio_console") if exporting else ()
    base = modules / version
    builtin = set((base / "modules.builtin").read_text().splitlines())
    driver_list = {}
    for path in dict.fromkeys((*network, *transfer)):
        name = f"kernel/{path}.ko"
        if name in builtin:
            continue
        raw = (base / name).read_bytes() if (base / name).is_file() else (
            lzma.decompress((base / (name + ".xz")).read_bytes()))
        if b"vermagic=" + version.encode() + b" " not in raw:
            raise ValueError(f"wrong driver version: {path}")
        (root / "lib/nixith" / Path(name).name).write_bytes(raw)
        driver_list[path] = Path(path).name + "\n"
    for filename, drivers in (("net-drivers", network), ("export-drivers", transfer)):
        if drivers:
            (root / "lib/nixith" / filename).write_text("".join(driver_list.get(d, "") for d in drivers))


def bootstrap(root, manager, version, *, live, joint, exporting, user=False):
    early_userspace(root, Path(env["BUSYBOX"]), joint=joint, exporting=exporting, network=not user)
    if joint:
        client = Path(env.get("NIXITH_CLIENT", source / "build/nixith-system"))
        trusted_program(root, client, "bin/nixith")
    elif live:
        shutil.copy(source / "boot/live", root / "bin/live")
    drivers(root, version, user=user, exporting=exporting)
    # Keep both tools usable with only the files in the guest. The selected
    # packages stay in their own layer and are never passed to ldd.
    trusted_program(root, nit_cli, "bin/nit")
    trusted_program(root, request_cli() if joint else nith, "bin/nith")
    for library in (root / "lib/nixith").glob("libsodium.so.*"):
        run("patchelf", "--set-rpath", "/lib/nixith", library)
    if manager == "ninit":
        trusted_program(root, ninit_bin / "ninit", "bin/ninit")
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


def metadata_sources():
    if "METADATA" in env:
        return (Path(env["METADATA"]),)
    cache = downloaded_metadata()
    if os.path.lexists(cache):
        info = cache.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError(f"expected a user-owned metadata directory: {cache}")
    return nit / "tests/fixtures/ripgrep", source / "configs/console/metadata", cache


def selection(lock, work, *, target="x86_64-linux"):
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
    if target not in ("x86_64-linux", "aarch64-linux") or platform != target:
        raise ValueError(f"expected a {target} package lock")
    attrs = [row[0] for row in packages]
    if "METADATA" in env:
        metadata = Path(env["METADATA"])
    else:
        metadata = work / "metadata"
        metadata.mkdir()
        for directory in metadata_sources():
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


def install(lock, root, *, target="x86_64-linux"):
    archives = Path(env.get("ARCHIVES", nit / "target/archives"))
    run(nit_cli, "install", "--root", root, "--archives", archives,
        *selection(lock, root.parent, target=target))


def include_catalogue(packages, lock, *, target="x86_64-linux"):
    directory = packages / "etc/nit"
    directory.mkdir(parents=True)
    for name, path in catalogue(lock).items():
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"expected regular catalogue input: {path}")
        shutil.copyfile(path, directory / name)
    # Check the copied inputs and the same lock used to resolve the graph.
    run(nit_cli, "list", "--config", directory, "--lock", lock, "--system", target)


def request_cli():
    host = source / "build/nith-host"
    return Path(env.get("NITH_HOST", env.get("NITH", host if host.is_file() else nith)))


def project_requests(entry, *, detect=False):
    """Use the Nith parser for platform selection, even if the lock is absent."""
    args = [request_cli(), "requests", "--with-system", entry]
    if detect:
        # Legacy x86 entries also support imports and named locks. Let the
        # complete compiler diagnose these. It still requires an x86 lock.
        result = sp.run(args, text=True, capture_output=True, timeout=30)
        if result.returncode:
            return None
        rows = result.stdout.splitlines()
    else:
        rows = run(*args).splitlines()
    if len(rows) < 2 or rows[0] not in local_index.TARGETS or rows[1:] != sorted(set(rows[1:])):
        raise ValueError("invalid project requests from nith")
    return rows[0], rows[1:]


def check_personal(entry, export, *, work, target="x86_64-linux", request=None, declared_only=False):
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
    platform, declared = request if request is not None else project_requests(entry)
    if platform != target:
        raise ValueError(f"expected {target}, found {platform} in the project")
    arm = target == "aarch64-linux"
    initial = source / "configs/arm64/system.nith" if arm else profiles / "ninit.nith"
    transitions = run(nith, "plan", initial, entry).splitlines()
    if {"stop console", "stop verify-package"}.intersection(transitions):
        raise ValueError("keep the console and verify-package services in the boot target")
    # The offline medium must use exactly this previously checked selection.
    # Check all pins, even entries not used in the boot selection.
    full = entry.parent / "catalog.lock"
    include_catalogue(work / "signed", full, target=target)
    allowed = work / "available"
    # Explicit NIT_* paths can supply either a bundled or an extended index.
    # Only the bundled one needs tools.nith to exclude the bootstrap BusyBox.
    if not arm and local_index.lock_id(full) == local_index.lock_id(profiles / "catalog.lock"):
        run(nith, "system", profiles / "tools.nith", allowed)
    else:
        allowed.mkdir()
        shutil.copyfile(full, allowed / "nit.lock")
    rows = (export / "nit.lock").read_text().splitlines()
    pool = (allowed / "nit.lock").read_text().splitlines()
    requested = set(declared)
    if arm and "busybox" in {row.split("\t")[0] for row in pool[1:]}:
        raise ValueError("busybox is already part of the boot image")
    if not requested.issubset({row.split("\t", 1)[0] for row in pool[1:]}):
        raise ValueError("requested packages must be available on the offline medium")
    if rows[0].rsplit("\t", 1)[0] != pool[0].rsplit("\t", 1)[0] or not set(rows[1:]).issubset(pool[1:]):
        raise ValueError("boot packages must be available on the offline medium")
    if declared_only:
        # A two-architecture archive needs the same declared optional names
        # on each side, even when the trusted catalogues have different sizes.
        signed = work / "signed/etc/nit"
        files = {name: signed / name for name in local_index.FILES}
        chosen = local_index.lock_for(nit_cli, files, declared, target=target)
        (allowed / "nit.lock").write_bytes(chosen)


def demo_project(entry, export, work, desktop, *, custom=False, export_inputs=None, target="x86_64-linux"):
    """Include a public example or an explicitly staged personal system project."""
    public = source / ("configs/arm64" if target == "aarch64-linux" else "configs/console")
    if custom:
        public = entry.parent
    elif (entry.absolute().parent != public or entry.name not in
            {"ninit.nith", "apps.nith", "dinit.nith", "iwc.nith", "dwr-rattle.nith", "tools.nith",
             "system.nith", "report.nith", "cross.nith", "user.nith"}):
        return
    relative = Path("etc/nixith/source")
    project = work / "project"
    project.mkdir()
    files = ("services.nith",) if desktop == "console" else ("services.nith", "desktop.nith")
    if entry.name in ("system.nith", "report.nith", "cross.nith", "user.nith"):
        files = ("report.nith",) if entry.name == "system.nith" and not custom else ()
    for path in (entry, *(public / name for name in files)):
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"expected regular demo source: {path}")
    # Normalize only the example lock filename. This keeps the graph layer
    # identical when changing the package selection from ninit to apps.
    text = entry.read_bytes()
    if not custom:
        text = text.replace(b'packages "apps.lock"', b'packages "nit.lock"')
        if entry.name == "cross.nith":
            text = text.replace(b'packages "cross.lock"', b'packages "nit.lock"')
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
            "--lock", project / "catalog.lock", "--system", target)
    (project / "etc").mkdir()
    for name in personal.ETC:
        if entry.name == "user.nith" and name == "motd":
            continue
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
    if export_inputs is not None:
        # Keep the six companion files from the exact project going into this image.
        personal.snapshot(project / "system.nith", export_inputs)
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


def offline_medium(work, *, joint, target="x86_64-linux", with_names=False):
    """Bundle the signed tools closure in a private guest profile. No host store paths are touched."""
    packages = work / "packages"
    root = packages / "var/lib/nit"
    root.mkdir(mode=0o700, parents=True)
    media = root / ".nit-offline"
    index = packages / "etc/nit"
    for item in ("nix", "profiles", "profile", ".nit-image", ".nit-origin.lock"):
        (packages / item).rename(root / item)
    for name in ("nix", "profile"):
        (packages / name).symlink_to("/var/lib/nit/" + name)

    pool = work / "pool"
    pool.mkdir()
    allowed = work / "available"
    if not allowed.exists():
        if target != "x86_64-linux":
            raise ValueError("the ARM64 offline selection is missing")
        run(nith, "system", source / "configs/console/tools.nith", allowed)
    lock = index / "available.lock"
    shutil.copyfile(allowed / "nit.lock", lock)
    base = set((root / "profiles/1/paths").read_text().splitlines())
    optional_bytes = stage_medium(pool, index, lock, index, target=target, base=base)
    if target == "aarch64-linux":
        # Explicit cross verification needs a regular root. Only the guest can
        # run the short, native offline command after the medium is attached.
        run(nit_cli, "verify", "--root", root.absolute(), "--config", index.absolute(),
            "--metadata", (index / "metadata").absolute(), "--system", target)
    if with_names:
        if __package__:
            from . import name_snapshot
        else:
            import name_snapshot
        name_snapshot.include(work)
    index.rename(media)
    index.symlink_to("/var/lib/nit/.nit-offline")
    if target == "x86_64-linux":
        run_env = {**env, "NIT_OFFLINE_ROOT": str(root.absolute())}
        sp.run([nit_cli, "verify"], check=True, env=run_env, stdout=sp.DEVNULL, timeout=30)
    with (work / "desktop/bin/interactive").open("a") as out:
        if joint:
            (media / "managed").touch()
            out.write("\n" + (source / "boot/system").read_text())
        else:
            out.write("\n" + (source / "boot/packages").read_text())
    return optional_bytes


def package_guide(work):
    """The personal package list need not contain the example jq."""
    guide = work / "desktop/bin/interactive"
    guide.write_text(guide.read_text()
                     .replace("nit available, nit install jq, nit rollback", "nit available, nit verify")
                     .replace("nit install jq", "nit install NAME").replace("nit remove jq", "nit remove NAME"))


def stage_medium(pool, media, lock, index, *, target, base=()):
    """Check all copied NARs with the guest's catalogue before omitting any boot files."""
    args = selection(lock, pool, target=target)
    metadata = media / "metadata"
    archives = media / "archives"
    metadata.mkdir()
    (archives / "nar").mkdir(parents=True)
    cache = Path(env.get("ARCHIVES", nit / "target/archives"))
    needed = set()
    optional_bytes = 0
    for row in run(nit_cli, "closure", *args).splitlines():
        path, _, size, codec, url, _ = row.split("\t")
        if path not in base:
            needed.add(url)
            optional_bytes += int(size)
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
        "--metadata", metadata, "--lock", lock, "--index", index / "index.tsv",
        "--key", index / "index.pub", "--signature", index / "index.sig",
        "--system", target, *args[args.index("--system") + 2:])
    rows = (pool / "verified/.nit-image").read_text().splitlines()[1:]
    if any(row.split("\t")[1] != "dir" for row in rows):
        raise ValueError("offline VM requires directory store objects")
    for archive in (archives / "nar").iterdir():
        if archive.relative_to(archives).as_posix() not in needed:
            archive.unlink()
    return optional_bytes


def arm64_medium(work, selection_file):
    """Keep foreign archives and their profile separate from the native /nix/store."""
    pool = work / "arm64"
    pool.mkdir()
    media = work / "packages/opt/nit-arm64"
    media.mkdir(mode=0o700, parents=True)
    index = work / "packages/etc/nit"
    lock = media / "nit.lock"
    shutil.copyfile(selection_file, lock)
    run(nit_cli, "list", "--config", index, "--lock", lock, "--system", "aarch64-linux")
    stage_medium(pool, media, lock, index, target="aarch64-linux")
    # Require the explicit-root verifier used by the guest before it executes ARM programs.
    run(nit_cli, "verify", "--config", index, "--root", (pool / "verified").absolute(),
        "--metadata", media / "metadata", "--system", "aarch64-linux")
    scripts = work / "desktop/bin"
    shutil.copy(source / "boot/arm64", scripts / "arm64")
    with (scripts / "interactive").open("a") as out:
        out.write("\necho 'ARM64 via QEMU in RAM. Try arm64 install, arm64 list, arm64 hello. Help: arm64'\n"
                  "echo 'Or start a service: svc start arm64-hello, then cat /run/arm64-hello.log'\n")


def guest_executable(command, files, links, *, personal=False):
    """Check a service program using only the archive's names, modes and link texts."""
    store = "/nix/store"
    boundary = store if command.startswith(store + "/") else ""
    if not boundary and not personal:
        mode = files.get(command, 0)
        return stat.S_ISREG(mode) and bool(mode & 0o111)

    execute = stat.S_IXOTH if personal else 0o111

    def traversable(mode):
        return stat.S_ISDIR(mode) and (not personal or mode & execute)

    if not command.startswith("/") or len(os.fsencode(command)) >= 4096:
        return False
    if boundary and not all(traversable(files.get(p, 0)) for p in ("/nix", store)):
        return False
    pending = command[len(boundary) + 1:].split("/")
    if any(part in ("", ".", "..") for part in pending):
        return False
    pending.reverse()
    parent = boundary
    hops = 0
    while pending:
        # Expand intermediate links before handling "..". A lexical normpath
        # would skip missing directories and collapse steps in the wrong tree.
        part = pending.pop()
        if part in ("", "."):
            continue
        if part == "..":
            if parent == boundary:
                return False
            parent = parent.rsplit("/", 1)[0]
            continue
        name = parent + "/" + part
        mode = files.get(name, 0)
        if traversable(mode):
            parent = name
        elif stat.S_ISLNK(mode):
            hops += 1
            target = links.get(name)
            if hops > 40 or not target or "\0" in target:
                return False
            if target.startswith("/"):
                if target != boundary and not target.startswith(boundary + "/"):
                    return False
                parent = boundary
                target = target[len(boundary) + 1:]
            expanded = "/".join([parent, target, *reversed(pending)])
            if len(os.fsencode(expanded)) >= 4096:
                return False
            pending.extend(reversed(target.split("/")))
        else:
            return not pending and stat.S_ISREG(mode) and bool(mode & execute)
    return False


def settings(export):
    config, commands = {}, []
    lines = (export / "settings").read_text().splitlines()
    if lines and lines[0] == "nith-system-2":
        raise ValueError("system.setup requires the Workstation installer, see make workstation-system")
    if not lines or lines[0] != "nith-system-1":
        raise ValueError("unknown system export version")
    for line in lines[1:]:
        key, value = line.split("\t")
        if key == "exec":
            commands.append(value)
        else:
            config[key] = value
    return config, commands


def service_project(entry, export, work, config, *, custom=False, export_inputs=None, target="x86_64-linux",
                    include_project=True):
    manager = config["init"]
    (work / "services/etc/nixith").mkdir(parents=True)
    (work / "services/etc/nixith/init").write_text(manager + "\n")
    services = work / "services/etc/nixith/services"
    if include_project:
        demo_project(entry, export, work, config["desktop"], custom=custom, export_inputs=export_inputs,
                     target=target)
    (export / "services").rename(services)
    if manager == "ninit":
        run(ninit_bin / "ninit", "--check", services)
    etc = work / "etc/etc"
    etc.mkdir(parents=True, exist_ok=True)
    for path in (export / "etc").iterdir():
        path.rename(etc / path.name)


def check_commands(work, commands, arm64_lock=None):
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
    if arm64_lock is not None:
        for name in ("file", "qemu-aarch64"):
            link = work / "packages/profile/bin" / name
            if not link.is_symlink() or not guest_executable(os.readlink(link), files, links):
                raise ValueError(f"missing executable for the ARM64 console: {name}")
    for cmd in commands:
        if not guest_executable(cmd, files, links):
            raise ValueError(f"missing regular executable in guest: {cmd}")


def user_interactive(original, current):
    """Use the current logout trap even on the first published 7.4 console.

    The console must stay up between the FIFO write and PID 1 sending
    SIGTERM. exec keeps the supervised PID. The timeout bounds a broken
    logout helper. Accept only the exact old and new public shell scripts.
    """
    first = "8d31d992ed32bc923621ef384808cf644c6b7238eb054645f47c277529710d21"
    if original != current and (not original or hashlib.sha256(original).hexdigest() != first):
        raise ValueError("unexpected user startup script interactive")
    return current


def user_console(work, *, arm=False):
    """One user service tree and shell for both UART implementations."""
    shell = work / "desktop/bin"
    shell.mkdir(parents=True)
    for name in ("svc", "off", "prepare-user", "user-session", "end-session", "console", "interactive"):
        dest = shell if name in ("console", "interactive") else work / "boot/bin"
        path = dest / name
        shutil.copy(source / "boot/user" / name, path)
        if arm and name in ("console", "prepare-user"):
            body = path.read_bytes()
            if body.count(b"/dev/ttyS0") != 2:
                raise ValueError(f"unexpected serial console in {name}")
            path.write_bytes(body.replace(b"/dev/ttyS0", b"/dev/ttyAMA0"))
    examples = work / "desktop/etc/nixith/user"
    examples.mkdir(parents=True)
    for name in ("services.nith", "greeting.nith"):
        shutil.copyfile(source / "configs/user" / name, examples / name)
        run(nith, "check", examples / name)


def assemble(entry, work, result, cache, *, live, offline, custom, export_inputs, arm64_lock, with_names=False):
    exporting = export_inputs is not None
    version = kernel_version(kernel)
    export = work / "config"
    run(nith, "system", entry, export)
    config, commands = settings(export)
    manager = config["init"]
    if manager not in ("ninit", "dinit") or config["desktop"] not in ("console", "iwc", "dwr-rattle"):
        raise ValueError("unsupported system profile")
    joint = live and offline
    if entry.absolute() == source / "configs/console/cross.nith" and arm64_lock is None:
        raise ValueError("use make cross to include the ARM64 package selection")
    if arm64_lock is not None and (live or offline or custom or manager != "ninit"
                                   or config["desktop"] != "console" or config["hostname"] != "nixith-cross"
                                   or entry.absolute() != source / "configs/console/cross.nith"):
        raise ValueError("the ARM64 medium requires the dedicated cross console")
    if with_names and not joint:
        raise ValueError("discover requires a temporary offline Nith system")
    if exporting and not joint:
        raise ValueError("export needs the offline Nith system")
    if custom:
        if not offline or entry.name != "system.nith":
            raise ValueError("personal snapshots require a verified offline medium")
        check_personal(entry, export, work=work, declared_only=not live)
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
    user = entry.absolute() == source / "configs/console/user.nith"
    if user and (config != dict(init="ninit", desktop="console", hostname="nixith-user")
                 or custom or live or offline or exporting):
        raise ValueError("the user console requires its own offline ninit profile")
    bootstrap(work / "boot", manager, version, live=live, joint=joint, exporting=exporting, user=user)
    if user:
        user_console(work)
    else:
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
    service_project(entry, export, work, config, custom=custom, export_inputs=export_inputs,
                    include_project=not custom or live)
    if arm64_lock is not None:
        arm64_medium(work, arm64_lock)
    check_commands(work, commands, arm64_lock)
    optional_bytes = offline_medium(work, joint=joint, with_names=with_names) if offline else 0
    finish_init(work, live=live, optional_bytes=optional_bytes)
    if custom and not live:
        package_guide(work)
    if exporting:
        with (work / "desktop/bin/interactive").open("a") as out:
            out.write((source / "boot/export-help").read_text())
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
    if user:
        manifest["console_uid"] = 1000
    (result / "generation.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    shutil.copyfile(export / "nit.lock", result / "nit.lock")
    return manifest


def build(entry, output, cache, *, quiet=False, live=False, offline=False, custom=False,
          export_inputs=None, arm64_lock=None, with_names=False):
    old = os.umask(0o022)
    try:
        result = _build(entry, output, cache, live=live, offline=offline, custom=custom,
                        export_inputs=export_inputs, arm64_lock=arm64_lock, with_names=with_names)
        if not quiet:
            print(f"{output}: Linux {result['kernel']} {result['system']['init']}"
                  f" initrd {result['initrd']}")
        return result
    finally:
        os.umask(old)


def _build(entry, output, cache, *, live, offline, custom, export_inputs, arm64_lock, with_names):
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
        manifest = assemble(entry, work, stage, cache, live=live, offline=offline, custom=custom,
                            export_inputs=export_inputs, arm64_lock=arm64_lock, with_names=with_names)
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
