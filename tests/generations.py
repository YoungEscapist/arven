#!/usr/bin/env python3
"""Exercise offline image publication and the component boundaries on Linux 7.4."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import image  # noqa: E402


def require(result, why):
    if not result:
        raise AssertionError(why)


def refused(action, error, message=""):
    try:
        action()
    except error as e:
        require(message in str(e), str(e))
    else:
        raise AssertionError("an invalid operation succeeded")


def identities(manifest, cache):
    digest = hashlib.sha256()
    blobs = {}
    for part in image.component_names:
        key = manifest["objects"][part]
        blob = cache / key
        before = blob.lstat()
        require(stat.S_ISREG(before.st_mode) and not before.st_mode & 0o222,
                f"expected read-only cache object {part}")
        require(image.sha(blob) == key, f"content hash mismatch {part}")
        blobs[part] = (key, before.st_dev, before.st_ino, before.st_mtime_ns)
        if part != "kernel":
            with blob.open("rb") as src:
                for chunk in iter(lambda: src.read(1048576), b""):
                    digest.update(chunk)
    require(digest.hexdigest() == manifest["initrd"], "object order or bytes changed")
    return blobs


def compare(before, after, changed):
    diff = {part for part in before if before[part] != after[part]}
    require(diff == changed, f"expected {changed}, saw {diff}")


def protections(work, good):
    sample = work / "sample"
    sample.write_bytes(b"sample")
    cache = work / "objects"
    cache.mkdir()
    key = image.sha(sample)
    (cache / key).symlink_to(sample)
    refused(lambda: image.save_object(sample, cache), ValueError, "invalid cache")
    (cache / key).unlink()
    (cache / key).write_bytes(b"forged")
    refused(lambda: image.save_object(sample, cache), ValueError, "invalid cache")
    stage = work / "stage"
    stage.mkdir()
    occupied = work / "occupied"
    occupied.mkdir()
    inode = occupied.stat().st_ino
    refused(lambda: image.publish(stage, occupied), FileExistsError)
    require(stage.exists() and occupied.stat().st_ino == inode, "overwrote a reserved directory")
    for item in (sample, occupied, cache / key):
        refused(lambda: image.build(work / "absent", item, cache), ValueError, "new generation")
    link = work / "link"
    link.symlink_to(work / "missing")
    refused(lambda: image.build(work / "absent", link, cache), ValueError, "new generation")
    require(not (work / "missing").exists(), "followed a dangling output")
    cache.chmod(0o777)
    refused(lambda: image.build(work / "absent", work / "result", cache), ValueError, "owned cache")
    bad = work / "broken"
    bad.mkdir()
    for name in ("bzImage", "initrd", "nit.lock"):
        shutil.copyfile(good / name, bad / name)
    doc = json.loads((good / "generation.json").read_text())
    manifest = bad / "generation.json"
    manifest.write_text(json.dumps({**doc, "kernel": "7.4.0-other"}))
    refused(lambda: image.validate(bad), ValueError, "does not match")
    manifest.write_text(json.dumps({**doc, "objects": {**doc["objects"], "etc": "../other"}}))
    refused(lambda: image.validate(bad), ValueError, "digest")
    manifest.write_text(json.dumps(doc))
    (bad / "nit.lock").write_bytes(b"edited")
    refused(lambda: image.validate(bad), ValueError, "hash mismatch")
    (bad / "nit.lock").unlink()
    (bad / "nit.lock").symlink_to((good / "nit.lock").resolve())
    refused(lambda: image.validate(bad), ValueError, "regular generation")
    print("PASS exclusive directory publication, cache and manifest rejection")


def exercise(path, cache, rebuild):
    original = image.validate(path / "ninit")
    first = identities(original, cache)
    for name, changes in (("apps", {"packages"}), ("dinit", {"services", "boot"})):
        other = image.validate(path / name)
        require((other["lock"] != original["lock"]) == (name == "apps"), "wrong package lock")
        compare(first, identities(other, cache), changes)
        print(f"PASS {name}: changed {', '.join(sorted(changes))}")
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        work = Path(tmp)
        protections(work, path / "ninit")
        if rebuild:
            old = os.umask(0o077)
            try:
                entry = image.source / "configs/console/ninit.nith"
                rebuilt = image.build(entry, work / "rebuilt", cache)
                require(original == rebuilt, "rebuilding the same profile changed the manifest")
                compare(first, identities(rebuilt, cache), set())
            finally:
                active = os.umask(old)
            require(active == 0o077, "image build did not restore umask")
            print("PASS deterministic generation, same six inodes and modification times")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="contains ninit, dinit and apps")
    parser.add_argument("--cache", type=Path, default=image.source / "build/objects")
    parser.add_argument("--rebuild", action="store_true", help="verify same-input reconstruction")
    args = parser.parse_args()
    exercise(args.directory, args.cache, args.rebuild)
