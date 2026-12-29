"""Host-only signed package slices. The project selects a digest, never a signing key."""
import hashlib
import json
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


class MissingCatalogue(ValueError):
    """The selected lock has no trusted catalogue on this host."""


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
        raise MissingCatalogue("missing local catalogue, run nixith-vm lock on the personal system.nith")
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


def catalogues(image):
    """Only the bundled trust anchor and the owner's signed registry are eligible."""
    if any(v in os.environ for v in OVERRIDES):
        raise ValueError("unset explicit NIT_INDEX, NIT_PUBKEY and NIT_SIGNATURE to combine local catalogues")
    builtin = image.source / "configs/console/catalog.lock"
    yield lock_id(builtin), {
        "index.tsv": image.nit / "catalog/small.tsv",
        "index.pub": image.nit / "tests/fixtures/demo.pub",
        "index.sig": image.nit / "tests/fixtures/demo.sig",
    }
    home = registry(image.source)
    if os.path.lexists(home):
        private(home)
        for folder in sorted(home.iterdir()):
            if re.fullmatch(r"[01][0-9abcdfghijklmnpqrsvwxyz]{51}", folder.name):
                yield folder.name, inputs(folder, folder.name)


def known(image, names=None):
    """Recover only rows authenticated by nit, with no evaluator or network."""
    pin = json.loads((image.nit / "nixpkgs.json").read_bytes())
    revision = pin.get("rev") if isinstance(pin, dict) else None
    if not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("invalid pinned nixpkgs revision")
    available = {}
    for key, files in catalogues(image):
        data = files["index.tsv"].read_bytes()
        if len(data) > MAX or digest(data) != key:
            raise ValueError("local catalogue digest changed")
        if not data.startswith(f"nit-index-v1\t{revision}\t".encode()):
            continue
        # Every project includes ripgrep. Its lock authenticates the entire
        # signed index and carries the digest of the bytes nit actually read.
        selected = lock_for(image.nit_cli, files, ["ripgrep"])
        header = selected.split(b"\n", 1)[0].split(b"\t")
        if header != [b"nit-lock-v1", b"nit-index-v1", revision.encode(),
                      b"x86_64-linux", b"sha256:" + key.encode(), b"1"]:
            raise ValueError("nit selected an unexpected catalogue")
        for line in data.decode("ascii").splitlines()[1:]:
            platform, name, version, path = line.split("\t")
            if name == "busybox" or (names is not None and name not in names):
                continue
            if available.setdefault((platform, name), (version, path)) != (version, path):
                raise ValueError(f"conflicting local package records for {platform} {name}")
    return revision, available


def reuse(image, names, *, no_nix):
    revision, rows = known(image, set(names))
    pairs = [(platform, name) for platform in sorted(TARGETS) for name in sorted(names)]
    absent = sorted({pair[1] for pair in pairs if pair not in rows})
    if absent:
        if no_nix:
            raise ValueError("missing from local signed catalogues: " + ", ".join(absent))
        return None
    lines = [f"nit-index-v1\t{revision}\t{len(pairs)}\n"]
    for pair in pairs:
        lines.append("\t".join((*pair, *rows[pair])) + "\n")
    return "".join(lines).encode("ascii")


def names_path(image):
    return Path(os.environ.get("NIT_NAMES", image.nit / "target/nixpkgs.names"))


def search(image, query, target):
    _, rows = known(image)
    needle = query.casefold()
    matches = [(name, version) for (platform, name), (version, _) in sorted(rows.items())
               if platform == target and needle in name.casefold()]
    for name, version in matches:
        print(f"{name}\t{version}\t{target}")
    return 0 if matches else 1


def generate(image, names, *, target="x86_64-linux", no_nix=False):
    """Publish a verified, user-local slice once. Keep the existing key on a race."""
    if any(v in os.environ for v in OVERRIDES):
        raise ValueError("unset explicit NIT_INDEX, NIT_PUBKEY and NIT_SIGNATURE before creating a local catalogue")
    source = image.nit / "catalog/local.py"
    signer = image.nit / "target/local-sign"
    names = sorted(names)
    data = reuse(image, names, no_nix=no_nix)
    if data is None:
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


def pins(image, requested, old, *, target="x86_64-linux", no_nix=False):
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
    return generate(image, pool, target=target, no_nix=no_nix)


def configure(image, entry, requested, optional, *, target="x86_64-linux", no_nix=False):
    template = entry.read_text()
    prefix = f'packages "catalog.lock" "{target}" '
    line = prefix + "[ripgrep]" + (" optional [hello]" if target == "aarch64-linux" else "")
    if template.splitlines().count(line) != 1:
        raise ValueError("expected the standard system template")
    if "ripgrep" in optional or set(requested).intersection(optional):
        raise ValueError("boot packages cannot be optional")
    lock = pins(image, [*requested, *optional], None, target=target, no_nix=no_nix)
    (entry.parent / "catalog.lock").write_bytes(lock)
    chosen = ", ".join(["ripgrep", *sorted(set(requested) - {"ripgrep"})])
    declaration = prefix + f"[{chosen}]"
    if optional:
        declaration += " optional [" + ", ".join(sorted(optional)) + "]"
    entry.write_text(template.replace(line, declaration))
