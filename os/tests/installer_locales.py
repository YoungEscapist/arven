#!/usr/bin/env python3
"""Check glibc's private locale search path and the packed system image."""
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import image  # noqa: E402
import installer_locales  # noqa: E402


def verify(root):
    installer_locales.stage(root)
    directory = root / "lib/foot/locale"
    names = (ROOT / "console_install/locales.txt").read_text().splitlines()
    assert len(names) == 21
    assert {p.name for p in directory.iterdir()} == {
        name.removesuffix(".UTF-8") + ".utf8" for name in [*names, "C.UTF-8"]
    }
    links = [p for p in directory.rglob("*") if p.is_symlink()]
    assert links
    for link in links:
        assert not os.path.isabs(os.readlink(link))
        assert link.resolve(strict=True).is_relative_to(directory)

    sundays = {"ru_RU": "Воскресенье", "uk_UA": "неділя", "be_BY": "Нядзеля",
               "kk_KZ": "Жексенбі", "zh_CN": "星期日", "ja_JP": "日曜日", "ko_KR": "일요일"}
    for name in [*names, "C.UTF-8"]:
        result = sp.run(["locale", "charmap", "day"],
                        env={"PATH": os.environ["PATH"], "LOCPATH": str(directory), "LC_ALL": name},
                        capture_output=True, check=True, timeout=10)
        assert not result.stderr, (name, result.stderr)
        charmap, days = result.stdout.decode("utf-8").splitlines()
        assert charmap == "UTF-8" and len(days.split(";")) == 7, name
        language = name.removesuffix(".UTF-8")
        if language in sundays:
            assert days.split(";")[0] == sundays[language], name

    archive = root.with_suffix(".cpio")
    image.cpio(root, archive)
    return image.sha(archive)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="locale-test-") as folder:
        console = Path(folder) / "console"
        workstation = Path(folder) / "workstation"
        expected = verify(console)
        # Simulate the C.utf8 directory already installed by foot.
        fallback = Path("lib/foot/locale/C.utf8")
        shutil.copytree(console / fallback, workstation / fallback)
        inode = (workstation / fallback).stat().st_ino
        assert verify(workstation) == expected
        assert (workstation / fallback).stat().st_ino == inode
    print("PASS 21 installer locales, C.UTF-8 fallback and reproducible system cpio")
