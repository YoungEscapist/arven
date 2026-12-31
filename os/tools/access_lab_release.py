#!/usr/bin/env python3
"""Stage public Access Lab examples from a reviewed archive without running any guest."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import zipfile

import access_console as app
import lab_release
import personal

ROOT = Path(__file__).resolve().parents[1]
TITLE = "NixithOS-Next-Access-Lab-7.4-r9"
DIGEST = "990ba555778b3ee9376066a39bdfd9f863d78716e2b41eb90fffc5aade754ef5"
RESULTS = ROOT / "docs/results/workstation-7.4"


def table(letter):
    rows = [["demo", "root", f"/bin/{letter}{i}", f"arg-{letter}{i}"] for i in range(64)]
    return ('system {\n  hostname = "audit"\n  init = ninit\n  etc = ["passwd"]\n'
            '  access = {\n    provider = doas-rs\n    permit = [\n      '
            + ',\n      '.join(map(json.dumps, rows)) + '\n    ]\n  }\n}\n').encode()


def files(program):
    path = program.resolve(strict=True)
    with personal.directory(path.parent) as fd:
        raw = personal.read(fd, path.name, 32 << 20)
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError("expected the reviewed Access Lab r9 launcher")
    guide = (ROOT / "docs/access-console.ru.md").read_bytes()
    if DIGEST.encode() not in guide:
        raise ValueError("launcher does not match the guide")
    guide = guide.replace(b"results/workstation-7.4/access-lab-r2/", b"screens/")
    guide = guide.replace(b"results/workstation-7.4/access-lab-r8/", b"")
    guide = guide.replace(b"results/workstation-7.4/access-lab-r9/", b"")
    guide = guide.replace(b"results/workstation-7.4/", b"")
    bundle = {"access-lab.pyz": raw, "README.ru.md": guide}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        app.validate(archive)
        for provider in app.PROVIDERS:
            entries = app.access_details.read(archive.read(provider + ".cpio"), provider)
            bundle[provider + ".nith"] = app.choice.example(provider)
            bundle[provider + ".full.nith"] = entries[b"etc/nixith/allow.nith"]
            bundle[provider + ".plan.txt"] = (app.access_details.summary(entries, provider) + "\n").encode()
    original = (ROOT / "configs/console/next-personal.nith").read_bytes()
    if original.count(b'"-u"') != 1 or original.count(b'"demo"') != 3:
        raise ValueError("unexpected Nith example")
    bundle["system-r7.nith"] = original
    bundle["system-r14.nith"] = (ROOT / "configs/console/next-r13.nith").read_bytes()
    bundle["changed.nith"] = original.replace(b'"-u"', b'"-g"')
    bundle["anna.nith"] = original.replace(b'"demo"', b'"anna"')
    for letter in ("a", "b"):
        bundle[f"table-{letter}.nith"] = table(letter)
    for name in ("disabled.nith", "overlap.nith", "audit.txt", "overlap.txt", "audit-diff.txt", "maximum.txt"):
        bundle[name] = (RESULTS / "access-lab-r8" / name).read_bytes()
    for name in ("exact-changed.txt", "exact-same.txt", "exact-provider.txt", "exact-maximum.txt"):
        bundle[name] = (RESULTS / "access-lab-r9" / name).read_bytes()
    for name in ("access-action.tsv", "access-pam.tsv"):
        bundle[name] = (RESULTS / name).read_bytes()
    for name in ("menu.png", "policy.png", "success.png", "retry.png", "restart.png"):
        bundle[f"screens/{name}"] = (RESULTS / "access-lab-r2" / name).read_bytes()
    return bundle


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("program", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o077)
    try:
        lab_release.publish(args.output, TITLE, "access-lab.pyz", files(args.program))
    except (OSError, ValueError, zipfile.BadZipFile, tarfile.TarError) as error:
        sys.exit(f"access lab release: {error}")
