"""Rebuild just the signed boot package layer of a public user generation."""
import json
import mmap
import os
from pathlib import Path
import shutil
import tempfile

import arm64_runtime as arm
import image
import local_index
import universal_guest as guest
import user_pool
import vm_diff


def _validate(folder, target):
    info = arm.validate(folder, saved=True, user=True) if target == arm.TARGET else image.validate(folder)
    if (info["kernel"] != arm.VERSION or info["system"] != user_pool.SYSTEM
            or info.get("console_uid") != 1000 or info.get("target", "x86_64-linux") != target):
        raise ValueError("expected the matching Linux 7.4.0 user generation")
    return info


def _selection(base, lock, target):
    """Allow only a new digest in header field five. Keep every package row byte-for-byte."""
    old = base / "nit.lock"
    original, replacement = local_index.lock_id(old), local_index.lock_id(lock)
    before, after = old.read_bytes(), lock.read_bytes()
    expected = before.split(b"\t", 5)
    expected[4] = b"sha256:" + replacement.encode()
    if (guest.selection(before, target)[2] != list(user_pool.INITIAL) or original == replacement
            or b"\t".join(expected) != after):
        raise ValueError("only the user catalogue digest may change")
    return before, after


def _packages(work, output, target):
    root, lock = work / "packages", output / "nit.lock"
    image.install(lock, root, target=target)
    image.include_catalogue(root, lock, target=target)
    metadata = os.environ.get("METADATA", work / "metadata")
    image.run(image.nit_cli, "verify", "--root", root, "--config", root / "etc/nit",
              "--metadata", metadata, "--system", target)
    source = root / "etc/nixith/source"
    source.mkdir(parents=True)
    shutil.copyfile(lock, source / "nit.lock")
    if target == arm.TARGET:
        shutil.copyfile(lock, source / "catalog.lock")
    image.cpio(root, output / "initrd")


def _assemble(work, base, info, target, before, after):
    output = work / "generation"
    output.mkdir(mode=0o700)
    lock = output / "nit.lock"
    lock.write_bytes(after)
    kernel = guest.TARGETS[target]
    shutil.copyfile(base / kernel, output / kernel)
    _packages(work, output, target)
    initrd = output / "initrd"
    digest = image.sha(initrd)  # Only the new packages layer so far.
    names = [b".nit-origin.lock", b"profiles/1/nit.lock", b"etc/nixith/source/nit.lock"]
    if target == arm.TARGET:
        names.append(b"etc/nixith/source/catalog.lock")
    files = dict.fromkeys([*names, b"profiles/1/paths"])
    # The packages archive comes first. Copy the remaining four CPIOs as a
    # single verified range. No member name from the guest becomes a host path.
    with (base / "initrd").open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        vm_diff.read_layers(data, info["objects"], collect=files)
        if image.parts[0] != "packages" or not files[b"profiles/1/paths"] or any(files[n] != before for n in names):
            raise ValueError("unexpected user package layer or embedded lock")
        start = next(end for name, _, _, end in vm_diff.records(data, 0) if name is None)
        with initrd.open("ab") as dst, memoryview(data)[start:] as rest:
            dst.write(rest)
    info["objects"]["packages"] = digest
    if target == arm.TARGET:
        info["sha256"].update({"initrd": image.sha(initrd), "nit.lock": image.sha(lock)})
    else:
        info.update(initrd=image.sha(initrd), lock=image.sha(lock))
    (output / "generation.json").write_text(json.dumps(info, sort_keys=True, indent=2) + "\n")
    actual = dict.fromkeys(files)
    vm_diff.contents(output, _validate(output, target), collect=actual)
    files.update(dict.fromkeys(names, after))
    if actual != files:
        raise ValueError("inconsistent new boot lock or changed user package closure")
    return output


def rebase(work, base, lock, target):
    """Use a fresh private workspace and a base already checked by user_image.verify_public."""
    if target not in guest.TARGETS or not os.getuid() or not os.geteuid():
        raise ValueError("expected a supported user target and an ordinary user")
    local_index.private(work)
    if any(work.iterdir()) or work.resolve(strict=True).is_relative_to(base.resolve(strict=True)):
        raise ValueError("expected an empty workspace outside the base generation")
    before, after = _selection(base, lock, target)
    info = _validate(base, target)
    output = work / "generation"
    mask = os.umask(0o022)
    try:
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            result = _assemble(Path(tmp).resolve(), base, info, target, before, after)
            image.publish(result, output)
    finally:
        os.umask(mask)
    return output
