#!/usr/bin/env python3
"""Package the reviewed Source Lab and its exact project/lock pairs for offline use."""
import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import zipfile

import personal
import source_console as app
from source_build_common import require

ROOT = Path(__file__).resolve().parents[1]
TITLE = "NixithOS-Next-Source-7.4-r5"
DIGEST = "5c2c5b0feed63e88fa1cae66b5bff045037530b2f649383e3b554189b92ed285"
ALIASES = {"hex": (app.X86, "hex"), "array": (app.X86, "array"),
           "header-arm": (app.arm.TARGET, "include"), "with-header-arm": (app.arm.TARGET, "header")}


def checksum(files):
    return "".join(f"{hashlib.sha256(files[n]).hexdigest()}  {n}\n" for n in sorted(files)).encode("ascii")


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
    output = output.absolute()
    parent = output.parent.resolve(strict=True)
    require(not os.path.lexists(output) and output.name not in ("", ".", ".."), "choose a new directory")
    path = program.resolve(strict=True)
    with personal.directory(path.parent) as fd:
        raw = personal.read(fd, path.name, 96 << 20)
    require(hashlib.sha256(raw).hexdigest() == DIGEST, "expected the reviewed Source Lab r5 launcher")
    guide = (ROOT / "docs/source-console.ru.md").read_bytes()
    require(DIGEST.encode() in guide, "launcher does not match the guide")
    files = examples(raw)
    files["source-lab.pyz"] = raw
    files["README.ru.md"] = guide.replace(b"[Source Kit](source-kit.ru.md)", b"Source Kit")
    files["SHA256SUMS"] = checksum(files)
    with tempfile.TemporaryDirectory(prefix=".source-kit-", dir=parent) as tmp:
        stage = Path(tmp) / TITLE
        stage.mkdir(mode=0o700)
        name = TITLE + ".tar.gz"
        with (stage / name).open("xb") as stream:
            with gzip.GzipFile(filename="", fileobj=stream, mode="wb", compresslevel=1, mtime=0) as gz, \
                    tarfile.open(fileobj=gz, mode="w|", format=tarfile.USTAR_FORMAT) as tar:
                for key in sorted(files):
                    target = stage / key
                    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                    target.write_bytes(files[key])
                    item = tarfile.TarInfo(TITLE + "/" + key)
                    item.size = len(files[key])
                    item.mode = 0o500 if key == "source-lab.pyz" else 0o400
                    target.chmod(item.mode)
                    tar.addfile(item, io.BytesIO(files[key]))
            stream.flush()
            os.fsync(stream.fileno())
        (stage / name).chmod(0o400)
        with (stage / name).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        (stage / "archive.sha256").write_text(f"{digest}  {name}\n", encoding="ascii")
        (stage / "archive.sha256").chmod(0o400)
        personal.publish(stage, parent / output.name)
    print(f"{DIGEST}  source-lab.pyz")
    print(f"{digest}  {name}")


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
