"""Host-only signed package slices. The project selects a digest, never a signing key."""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile


NIX32 = "0123456789abcdfghijklmnpqrsvwxyz"
MAX = 1024 * 1024
BASE = frozenset(("fd", "hello", "jq", "ripgrep", "tree"))
ARM_BASE = frozenset(("hello", "ripgrep"))
TARGETS = ("x86_64-linux", "aarch64-linux")
FILES = ("index.tsv", "index.pub", "index.sig")
OVERRIDES = ("NIT_INDEX", "NIT_PUBKEY", "NIT_SIGNATURE")


def registry(source):
    return Path(os.environ.get("NIXITH_CATALOGS", source / "build/catalogs"))


def digest(data):
    """Same Nix32 representation as the hash in nit-lock-v1."""
    value = int.from_bytes(hashlib.sha256(data).digest(), "little")
    return "".join(NIX32[(value >> shift) & 31] for shift in range(255, -1, -5))


def lock_id(lock):
    info = lock.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX:
        raise ValueError(f"invalid lock file: {lock}")
    with lock.open("rb") as stream:
        fields = stream.readline(512).decode("ascii").removesuffix("\n").split("\t")
    if (len(fields) != 6 or fields[:2] != ["nit-lock-v1", "nit-index-v1"]
            or not re.fullmatch(r"sha256:[01][0-9abcdfghijklmnpqrsvwxyz]{51}", fields[4])):
        raise ValueError(f"invalid lock header: {lock}")
    return fields[4].removeprefix("sha256:")


def private(folder):
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f"expected a private, user-owned catalogue directory: {folder}")


def inputs(folder, key):
    private(folder)
    if {item.name for item in folder.iterdir()} != set(FILES):
        raise ValueError("unexpected contents of a signed catalogue")
    result = {name: folder / name for name in FILES}
    sizes = {"index.pub": 32, "index.sig": 64}
    for name, file in result.items():
        info = file.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022
                or not 0 < info.st_size <= MAX or (name in sizes and info.st_size != sizes[name])):
            raise ValueError(f"invalid local catalogue file: {file}")
    if digest(result["index.tsv"].read_bytes()) != key:
        raise ValueError("local catalogue does not match the requested digest")
    # nit still validates the signature, the entire index and the exact selection.
    return result


def lookup(source, nit, lock):
    key = lock_id(lock)
    if any(v in os.environ for v in OVERRIDES):
        return None
    # The built-in catalogue always uses its original, independently supplied key.
    sample = nit / "catalog/small.tsv"
    if sample.is_file() and key == digest(sample.read_bytes()):
        return None
    home = registry(source)
    if os.path.lexists(home):
        private(home)
        if os.path.lexists(home / key):
            return inputs(home / key, key)
    if sample.is_file():
        raise ValueError("missing local catalogue, run nixith-vm lock on the personal system.nith")
    return None


def lock_for(cli, files, names, *, target="x86_64-linux"):
    return sp.check_output([cli, "lock", "--index", files["index.tsv"], "--key", files["index.pub"],
                            "--signature", files["index.sig"], "--system", target, *names],
                           timeout=30)


def sync_registry(home):
    # The signer synced files and their private directory. Persist its name
    # and the registry name before publishing a lock that refers to them.
    for folder in (home, home.parent):
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def generate(image, names, *, target="x86_64-linux"):
    """Publish a verified, user-local slice once. Keep the existing key on a race."""
    if any(v in os.environ for v in OVERRIDES):
        raise ValueError("unset explicit NIT_INDEX, NIT_PUBKEY and NIT_SIGNATURE before creating a local catalogue")
    source = image.nit / "catalog/local.py"
    signer = image.nit / "target/local-sign"
    names = sorted(names)
    data = sp.check_output([sys.executable, source, *names], timeout=180)
    if not 0 < len(data) <= MAX:
        raise ValueError("unexpected index size")
    key = digest(data)
    home = registry(image.source)
    if home.parent == image.source / "build":
        home.parent.mkdir(exist_ok=True)
    home.mkdir(mode=0o700, exist_ok=True)
    private(home)
    dest = home / key
    if not os.path.lexists(dest):
        if not os.access(signer, os.X_OK):
            raise ValueError("build the local publisher with make local-sign")
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            candidate = Path(tmp) / "candidate.tsv"
            candidate.write_bytes(data)
            stage = Path(tmp) / "release"
            sp.run([signer, candidate, stage], check=True, timeout=30)
            generated = lock_for(image.nit_cli, inputs(stage, key), names, target=target)
            trial = Path(tmp) / "catalog.lock"
            trial.write_bytes(generated)
            if lock_id(trial) != key:
                raise ValueError("nit selected an unexpected index")
            try:
                image.publish(stage, dest)
            except FileExistsError:
                pass
    result = lock_for(image.nit_cli, inputs(dest, key), names, target=target)
    sync_registry(home)
    return result


def pool_for(requested, *, target="x86_64-linux"):
    if target not in TARGETS:
        raise ValueError(f"unknown package platform: {target}")
    if (len(requested) != len(set(requested))
            or any(not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", n) for n in requested)):
        raise ValueError("use distinct top-level package names")
    selection = sorted(set(requested) - {"ripgrep"})
    if "busybox" in requested:
        raise ValueError("busybox is already part of the boot image")
    base = ARM_BASE if target == "aarch64-linux" else BASE
    pool = base.union(selection)
    if len(pool) > 128:
        raise ValueError("too many package names for one local catalogue")
    return pool


def pins(image, requested, old, *, target="x86_64-linux"):
    """Reuse an exact available set, including its trusted key, without Nix."""
    pool = pool_for(requested, target=target)
    if pool.issubset(BASE):
        if target == "x86_64-linux":
            return (image.source / "configs/console/catalog.lock").read_bytes()
        builtin = image.source / "configs/arm64/catalog.lock"
        return lock_for(image.nit_cli, image.catalogue(builtin), sorted(pool), target=target)
    if old is not None:
        key = lock_id(old)
        registered = registry(image.source)
        if os.path.lexists(registered):
            private(registered)
            if os.path.lexists(registered / key):
                files = inputs(registered / key, key)
                # A forged project cannot change keys or substitute a different slice.
                rows = files["index.tsv"].read_bytes().decode("ascii").splitlines()[1:]
                names = [row.split("\t")[1] for row in rows
                         if row.startswith(target + "\t") and row.count("\t") == 3]
                if names == sorted(pool):
                    result = lock_for(image.nit_cli, files, names, target=target)
                    sync_registry(registered)
                    return result
    return generate(image, pool, target=target)


def configure(image, entry, requested, optional, *, target="x86_64-linux"):
    template = entry.read_text()
    prefix = f'packages "catalog.lock" "{target}" '
    line = prefix + "[ripgrep]" + (" optional [hello]" if target == "aarch64-linux" else "")
    if template.splitlines().count(line) != 1:
        raise ValueError("expected the standard system template")
    if "ripgrep" in optional or set(requested).intersection(optional):
        raise ValueError("boot packages cannot be optional")
    (entry.parent / "catalog.lock").write_bytes(pins(image, [*requested, *optional], None, target=target))
    chosen = ", ".join(["ripgrep", *sorted(set(requested) - {"ripgrep"})])
    declaration = prefix + f"[{chosen}]"
    if optional:
        declaration += " optional [" + ", ".join(sorted(optional)) + "]"
    entry.write_text(template.replace(line, declaration))
