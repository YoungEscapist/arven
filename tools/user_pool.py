"""Append a signed program selection to a fixed UID 1000 VM without replacing any store path."""
import hashlib
import mmap
import os
from pathlib import Path
import stat

import image
import local_index
import vm_diff


INITIAL = ("hello", "ripgrep")
PROGRAMS = ("fd", "hello", "jq", "ripgrep", "tree")
SYSTEM = {"hostname": "nixith-user", "init": "ninit", "desktop": "console"}


def check_tree(data, root):
    """Match the CPIO to nit's verified tree. Never use a guest name to open a host file."""
    expected = {os.fsencode(p.relative_to(root)): p for p in root.rglob("*")}
    del expected[b"etc"]  # Shared by multiple layers.
    offset = 0
    for part in image.parts:
        for name, mode, start, end in vm_diff.records(data, offset):
            if name is None:
                offset = end
                break
            if name == b"etc":
                if mode != stat.S_IFDIR | 0o755 or start != end:
                    raise ValueError("unexpected /etc directory in user image")
                continue
            if (name.partition(b"/")[0] not in (b"nix", b"profile", b"profiles") and
                    not name.startswith((b".nit-", b"etc/nit/")) and name != b"etc/nit"):
                continue
            path = expected.pop(name, None)
            if path is None or part != "packages":
                raise ValueError("unexpected or repeated user package path")
            meta = path.lstat()
            # Compare the type before any read. The verified tree contains
            # guest symlinks which must never be dereferenced on this host.
            if mode != meta.st_mode:
                raise ValueError(f"user package mode differs from the signed inputs: {name!r}")
            if stat.S_ISREG(mode):
                with memoryview(data)[start:end] as content:
                    equal = end - start == meta.st_size and hashlib.sha256(content).hexdigest() == image.sha(path)
            elif stat.S_ISLNK(mode):
                equal = data[start:end] == os.readlink(os.fsencode(path))
            else:
                equal = stat.S_ISDIR(mode) and start == end
            if not equal:
                raise ValueError(f"user package differs from the signed inputs: {name!r}")
    if expected:
        raise ValueError("user VM is missing verified package files")


def verify_base(root, verified, index, media, lock, recorded, target):
    """Check the original graph and generation against the same signed objects as the larger selection."""
    # The only data copied out of the guest are bounded, fixed-name regular
    # files. nit verify validates both of them before we use the path list.
    (verified / "nix").rename(root / "nix")
    profile = root / "profiles/1"
    (profile / "bin").mkdir(parents=True)
    (root / "profile").symlink_to("profiles/1")
    for name in ("hello", "rg"):
        (profile / "bin" / name).symlink_to(os.readlink(verified / "profiles/1/bin" / name))
    (profile / "parent").write_bytes(b"0\n")
    (profile / "nit.lock").write_bytes(lock)
    (root / ".nit-origin.lock").write_bytes(lock)
    (profile / "paths").write_bytes(recorded[b"profiles/1/paths"])
    (root / ".nit-image").write_bytes(recorded[b".nit-image"])
    image.run(image.nit_cli, "verify", "--root", root, "--config", index,
              "--metadata", media / "metadata", "--system", target)
    return set((profile / "paths").read_text().splitlines())


def stage(work, base, info, layer, target, *, names=PROGRAMS):
    """Prepare new /nix/store objects and /etc/nit metadata in a disposable layer. Return the added count."""
    if tuple(sorted(local_index.pool_for(names))) != tuple(names):
        raise ValueError("the user package pool must be sorted and include the five basic programs")
    if (target not in local_index.TARGETS or not isinstance(info, dict)
            or info.get("target", "x86_64-linux") != target or not isinstance(info.get("objects"), dict)
            or not set(image.parts).issubset(info["objects"])
            or info.get("kernel") != "7.4.0" or info.get("console_uid") != 1000 or info.get("system") != SYSTEM):
        raise ValueError("expected the matching Linux 7.4.0 user VM")
    if not stat.S_ISDIR(base.lstat().st_mode) or not stat.S_ISDIR(work.lstat().st_mode):
        raise ValueError("expected real user VM and work directories")
    for name, limit in (("nit.lock", local_index.MAX), ("initrd", 256 << 20)):
        meta = (base / name).lstat()
        if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= limit:
            raise ValueError(f"invalid user VM input: {name}")
    etc = layer / "etc"
    if (not stat.S_ISDIR(layer.lstat().st_mode) or os.path.lexists(layer / "nix")
            or os.path.lexists(etc) and (not stat.S_ISDIR(etc.lstat().st_mode) or os.path.lexists(etc / "nit"))):
        raise ValueError("user package layer would replace an existing path")
    work = work.resolve(strict=True)
    root, pool, media = work / "boot", work / "pool", work / "media"
    root.mkdir(mode=0o700)
    pool.mkdir()
    media.mkdir()
    image.include_catalogue(root, base / "nit.lock", target=target)
    index = root / "etc/nit"
    files = {name: index / name for name in local_index.FILES}
    lock = local_index.lock_for(image.nit_cli, files, INITIAL, target=target)
    if (base / "nit.lock").read_bytes() != lock:
        raise ValueError("unexpected user boot lock")
    expected = {b"etc/nit/" + name.encode(): path.read_bytes() for name, path in files.items()}
    for name in (b".nit-origin.lock", b"profiles/1/nit.lock", b"etc/nixith/source/nit.lock"):
        expected[name] = lock
    if target == "aarch64-linux":
        expected[b"etc/nixith/source/catalog.lock"] = lock
    recorded = dict.fromkeys([*expected, b"profiles/1/paths", b".nit-image"])
    with (base / "initrd").open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        vm_diff.read_layers(data, info["objects"], collect=recorded)
        if not all(recorded.values()) or not expected.items() <= recorded.items():
            raise ValueError("inconsistent signed catalogue or user boot profile")
        available = media / "available.lock"
        available.write_bytes(local_index.lock_for(image.nit_cli, files, names, target=target))
        image.stage_medium(pool, media, available, index, target=target)
        verified = pool / "verified"
        initial = verify_base(root, verified, index, media, lock, recorded, target)
        full = set((verified / "profiles/1/paths").read_text().splitlines())
        store = root / "nix/store"
        if not initial < full or {"/nix/store/" + p.name for p in store.iterdir()} != full:
            raise ValueError("inconsistent user package closure")
        additions = work / "additions"
        additions.mkdir()
        for name in sorted(full - initial):
            item = store / Path(name).name
            item.rename(additions / item.name)
        check_tree(data, root)

    # Keep the original /etc/nit identity. No NAR, signing key or profile
    # from the temporary full installation belongs in this layer.
    etc.mkdir(exist_ok=True)
    nit = etc / "nit"
    (nit / "archives/nar").mkdir(parents=True)
    (media / "metadata").rename(nit / "metadata")
    available.rename(nit / "available.lock")
    (nit / "managed").touch()
    (layer / "nix").mkdir()
    additions.rename(layer / "nix/store")
    return len(full - initial)
