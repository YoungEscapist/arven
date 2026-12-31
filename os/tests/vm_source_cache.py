#!/usr/bin/env python3
"""Exercise cold, shared and warm Source Lab builds in consecutive diskless guests."""
import argparse
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import zipfile

from boot import Serial  # noqa: F401
import source_console as app
from vm_source_try import CASES, session
from vm_universal import require


def directory(path):
    files = {}
    for entry in path.iterdir():
        info = entry.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unexpected link or device")
        files[entry.name] = entry.read_bytes()
    return files


def snapshot(folder):
    return {f: (s.st_ino, s.st_size, s.st_mode, s.st_ctime_ns)
            for f in folder.rglob("*") for s in (f.lstat(),)}


def exercise(args, temp):
    platform = app.arm.TARGET if args.arm else app.X86
    other = app.X86 if args.arm else app.arm.TARGET
    archive = args.archive.resolve(strict=True)
    fixtures = args.results.resolve(strict=True)
    cache = temp / "cache"
    cache.mkdir(mode=0o700)
    # A complete hit on the other architecture must not supply a single byte.
    shutil.copytree(fixtures / other / "header", cache / (other + "-header"))
    with zipfile.ZipFile(archive) as source:
        _, projects, locks = app.validate(source)
    runs = [
        ("header", (), "nith"),
        ("array", ("xxd",), "nxsrc"),
        ("include", ("xxd",), "nxsrc"),
        ("hex", (), "nxsrc"),
        ("array", ("xxd", "c"), "nith"),
        ("header", ("xxd", "header"), "nxsrc"),
    ]
    completed = set()
    for i, (case, expected, extension) in enumerate(runs):
        work = temp / str(i)
        work.mkdir()
        choice = CASES[case]
        key = (platform, *choice)
        expected_files = directory(fixtures / platform / case)
        require(locks[key] == expected_files["build.lock"], "fixture lock mismatch")
        if args.choose:
            extension = "nith"
        request = work / ("selected." + extension)
        body = projects[key] if extension == "nxsrc" else expected_files["options.nith"]
        launcher = [sys.executable, "-I", archive, "--try", request.name, "--cache", cache,
                    "--require-build-lock", fixtures / platform / case / "build.lock"]
        if args.tcg:
            launcher.append("--tcg")
        export = i == 1
        if export:
            launcher.extend(("--save-results", "results", "--save", "kept.nxsrc"))
        nars = tuple(app.results.NAMES[n] for n in app.results.NODES[choice])
        reused = {app.results.NAMES[n] for n in expected}
        before = snapshot(cache)
        if args.choose:
            from source_choose_pty import from_cache
            from_cache(archive, work, request, platform, cache, choice, nars, reused)
            require(request.read_bytes() == body and stat.S_IMODE(request.stat().st_mode) == 0o600,
                    "menu saved unexpected Nith project")
            require(before == snapshot(cache), "the menu modified the cache")
        else:
            request.write_bytes(body)
        session(launcher, work, platform, case, locks[key], nars, reused, not export)
        after = snapshot(cache)
        require(all(after.get(k) == v for k, v in before.items()), "a previous result was changed")
        if case in completed:
            require(before == after, "a warm hit changed the cache")
        completed.add(case)
        require({p.name for p in cache.iterdir()} ==
                {other + "-header", *(platform + "-" + key for key in completed)}, "extra cache entry")
        dest = cache / app.source_cache.label(key)
        require(directory(dest) == expected_files, "cached files differ from independently verified results")
        require(stat.S_IMODE(dest.lstat().st_mode) == 0o700
                and all(stat.S_IMODE(p.lstat().st_mode) == 0o400 for p in dest.iterdir()), "cache permissions")
        allowed = {"home", "bin", request.name}
        if export:
            require(directory(work / "results") == expected_files, "explicit result export changed")
            require((work / "kept.nxsrc").read_bytes() == projects[key], "saved project changed")
            allowed.update(("results", "kept.nxsrc"))
        require({f.name for f in work.iterdir()} == allowed and not any((work / "home").iterdir())
                and request.read_bytes() == body, "unexpected host state")
        print(f"PASS {platform} {case}, {len(reused)}/{len(nars)} reused, "
              f"{2 * (len(nars) - len(reused))} build guests, profile activated and rolled back", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--arm", action="store_true")
    parser.add_argument("--choose", action="store_true", help="select every input through the interactive menu")
    parser.add_argument("--tcg", action="store_true")
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary account")
    with tempfile.TemporaryDirectory(prefix="source-cache-") as directory_name:
        exercise(parser.parse_args(), Path(directory_name))
