#!/usr/bin/env python3
"""Check authentication in the RAM guest after the launcher's input checks."""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys
import zipfile

from source_builder_inputs import flipped, require

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import source_builder as builder  # noqa: E402


def challenge(archive, files, kits, args, name, key):
    ident = f"{args.system}/{name}.zip"
    body = builder.payload(archive, files, ident)
    system, steps, data = builder.select(files, kits, ident, body)
    if key == "source":
        member = next(file for file in data if file.startswith("inputs/") and not file.endswith(".nar"))
    elif key == "tool":
        member = max((file for file in data if file.startswith("inputs/")), key=lambda f: len(data[f]))
    elif key == "dependency":
        member = steps[0].archive
        steps = steps[1:]  # test the consuming node alone
    else:
        member = key
    data[member] = flipped(data[member])
    try:
        builder.reproduce(archive, files, system, steps, data, args.tcg)
    except ValueError as exc:
        report = str(exc)
        require("NIT-SOURCE Linux 7.4.0 ninit" in report
                and "ninit: authenticate-inputs failed" in report
                and "NIXITH-SHUTDOWN" in report and "builder uid=" not in report
                and "inspector uid=" not in report, f"unexpected refusal for {key}: {exc}")
        print(f"PASS {system} rejected {key} before the build service", flush=True)
    else:
        raise ValueError(f"guest accepted altered {key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--system", choices=builder.SYSTEMS, default=builder.X86)
    parser.add_argument("--tcg", action="store_true")
    cases = ("options.nith", "build.lock", "selection.lock", "inputs.tsv", "meta/index.sig",
             "meta/recipe.sig", "source", "tool", "dependency")
    parser.add_argument("--case", choices=cases, action="append")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.environ.setdefault("QEMU_AARCH64", builder.arm.local_qemu(ROOT))
    with zipfile.ZipFile(args.archive) as archive:
        files, kits = builder.validate(archive)
        for key in args.case or cases:
            challenge(archive, files, kits, args, "header-reuse" if key == "dependency" else "hex", key)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError, zipfile.BadZipFile) as error:
        sys.exit(f"vm-source-builder-reject: {error}")
