"""Compile the installer's UTF-8 locales for the guest's private glibc LOCPATH."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess as sp
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
LOCPATH = Path("lib/foot/locale")


def compile_locale(directory, name):
    # glibc normalizes the UTF-8 codeset to utf8 when searching LOCPATH.
    sp.run(["localedef", "--no-archive", "--no-hard-links", "--little-endian",
            "-f", "UTF-8", "-i", name, directory / (name + ".utf8")],
           env={"PATH": os.environ["PATH"], "LC_ALL": "C"}, check=True, timeout=60)


def share_categories(directory, target):
    # newc serializes hard links as separate files. Share identical locale
    # tables via relative symlinks, in a fixed order independent of build jobs.
    sources = {}
    fallback = target / "C.utf8/LC_CTYPE"
    if fallback.is_file():
        sources[(fallback.name, sha256(fallback.read_bytes()).digest())] = fallback
    for path in sorted(directory.rglob("*")):
        if path.is_dir():
            path.chmod(0o755)
            continue
        path.chmod(0o644)
        if path.stat().st_size < 4096:
            continue
        key = (path.name, sha256(path.read_bytes()).digest())
        destination = target / path.relative_to(directory)
        source = sources.setdefault(key, destination)
        if destination != source:
            path.unlink()
            path.symlink_to(os.path.relpath(source, destination.parent))


def stage(root):
    locales = (ROOT / "console_install/locales.txt").read_text(encoding="ascii").splitlines()
    if (not locales or len(set(locales)) != len(locales)
            or any(not re.fullmatch(r"[a-z]{2}_[A-Z]{2}\.UTF-8", name) for name in locales)):
        raise ValueError("invalid installer locale list")
    names = [name.removesuffix(".UTF-8") for name in locales]
    target = root / LOCPATH
    target.mkdir(parents=True, exist_ok=True)
    # Workstation already ships C.utf8 with foot. Console needs the same fallback.
    fallback = target / "C.utf8"
    if not fallback.is_dir():
        names.append("C")
    with TemporaryDirectory(dir=target.parent) as folder:
        directory = Path(folder)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda name: compile_locale(directory, name), names))
        share_categories(directory, target)
        for path in sorted(directory.iterdir()):
            path.rename(target / path.name)
