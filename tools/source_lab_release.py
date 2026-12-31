#!/usr/bin/env python3
"""Package the reviewed Source Lab and its exact project/lock pairs for offline use."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import stat
import sys
import tarfile
import zipfile

import lab_release
import personal
import source_console as app
from source_build_common import require

ROOT = Path(__file__).resolve().parents[1]
TITLE = "NixithOS-Next-Source-7.4-r8"
DIGEST = "794749e815c63e5d9824f6ea1b58193d5e41ac4ec1a41d80155a91ed931e9924"
ALIASES = {"hex": (app.X86, "hex"), "array": (app.X86, "array"),
           "header-arm": (app.arm.TARGET, "include"), "with-header-arm": (app.arm.TARGET, "header")}


def examples(raw):
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        rows, projects, locks = app.validate(archive)
        for key in sorted(projects):
            system, kind, choice = key
            name = app.trial.NAMES[kind, choice]
            template = f"{system}/{kind}/{choice}.options.nith"
            base = f"examples/{system}/{name}"
            files[base + ".nith"] = app.results.verified(archive.read(template), rows, template)
            files[base + ".nxsrc"] = projects[key]
            files[base + ".lock"] = locks[key]
    require(len(files) == 24, "expected eight complete examples")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", allowZip64=False) as archive:
        for name, payload in files.items():
            entry = zipfile.ZipInfo(name, (2026, 12, 31, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o400) << 16
            archive.writestr(entry, payload, compress_type=zipfile.ZIP_DEFLATED)
    files["source-examples.zip"] = buf.getvalue()
    for alias, (system, case) in ALIASES.items():
        for suffix in (".nxsrc", ".lock"):
            files[alias + suffix] = files[f"examples/{system}/{case}{suffix}"]
    return files


def release(program, output):
    path = program.resolve(strict=True)
    with personal.directory(path.parent) as fd:
        raw = personal.read(fd, path.name, 96 << 20)
    require(hashlib.sha256(raw).hexdigest() == DIGEST, "expected the reviewed Source Lab r8 launcher")
    guide = (ROOT / "docs/source-console.ru.md").read_bytes()
    require(DIGEST.encode() in guide, "launcher does not match the guide")
    files = examples(raw)
    for locale in ("ru", "en"):
        name = f"menu.{locale}.txt"
        data = (ROOT / "docs/results/source-7.4/r8" / name).read_bytes()
        require(data.startswith(b"  NixithOS Next") and b"\x1b" not in data and b"c_array = true" in data,
                "missing terminal example")
        files[name] = data
    report = (ROOT / "docs/results/source-7.4/r6/verification.tsv").read_bytes()
    require(len(report.splitlines()) == 19, "incomplete Source Lab verification report")
    files["verification.tsv"] = report
    builds = (ROOT / "docs/results/source-7.4/r7/build-only.tsv").read_bytes()
    require(hashlib.sha256(builds).hexdigest() == "14c95eb8c178cd3c4204174a3e1f37795293a3ef35adb092cd3afda584e42b7f",
            "expected the reviewed 20 build-only results")
    files["build-only.tsv"] = builds
    files["build-only.ru.md"] = (ROOT / "docs/results/source-7.4/r7/README.ru.md").read_bytes()
    fill = (ROOT / "docs/results/source-7.4/r8/fill-cache.tsv").read_bytes()
    require(hashlib.sha256(fill).hexdigest() == "144e9ba6537034df4b95c080242ddf4be031e94001a9fdd9c672234b9febeca9",
            "expected the reviewed nine cache fill results")
    files["fill-cache.tsv"] = fill
    files["source-lab.pyz"] = raw
    files["README.ru.md"] = (guide.replace(b"[Source Kit](source-kit.ru.md)", b"Source Kit")
                              .replace(b"](results/source-7.4/r6/", b"](")
                              .replace(b"](results/source-7.4/r7/README.ru.md)", b"](build-only.ru.md)")
                              .replace(b"](results/source-7.4/r7/", b"](")
                              .replace(b"](results/source-7.4/r8/", b"]("))
    lab_release.publish(output, TITLE, "source-lab.pyz", files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("program", type=Path)
    parser.add_argument("output", type=Path)
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        release(args.program, args.output)
    except (OSError, ValueError, zipfile.BadZipFile, tarfile.TarError) as error:
        sys.exit(f"source lab release: {error}")
