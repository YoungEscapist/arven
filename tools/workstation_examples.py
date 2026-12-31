#!/usr/bin/env python3
"""Build a reproducible ZIP of the reviewed System first-login presets."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

import installer_profile
import workstation_system as system
import workstation_uutils

LEGACY = "system-r7-projects"
WITH_DRAFT = "system-r9-projects"
WITH_NETWORK = "system-r10-projects"
WITH_CATALOG = "system-r12-projects"
WITH_TOOLS = "system-r13-projects"
WITH_R17 = "system-r17-projects"
# Only public, synthetic examples. Recompile every generated project before archiving.
PRESETS = {
    "search": ("fd", "fzf", "tree"),
    "edit": ("file", "micro", "which"),
    "measure": ("hyperfine", "jq", "which"),
    "inspect": ("fd", "file", "jq", "tree", "which"),
    "all": installer_profile.CATALOG,
    "transfer": installer_profile.CATALOG,
}
DOCS = system.ROOT / "docs/results/workstation-7.4"
FILES = {"next.nith", "workstation.nith", "etc/passwd", "etc/group"}


def substitute(data, old, new):
    if data.count(old) != 1:
        raise ValueError(f"unexpected personal template for {old!r}")
    return data.replace(old, new)


def projects(nith, ninit, engine, draft=False, network=False, catalog=False, tools=False, *, r17=False):
    catalog = catalog or tools or r17
    network = network or catalog
    if r17:
        entry = "next-r17.nith"
    else:
        entry = "next-r13.nith" if tools else "next-network.nith" if network else "next-personal.nith"
    original = system.compile_project(system.BASE / entry, nith, ninit, engine)
    if original.sources.keys() != FILES or original.personal != "fd,jq":
        raise ValueError("unexpected set of public project files")
    source = original.sources["next.nith"]
    if r17 and (original.tools is None
                or workstation_uutils.selected(original.tools) != workstation_uutils.REVIEWED):
        raise ValueError("unexpected System r17 uutils selection")
    with tempfile.TemporaryDirectory(prefix="nith-presets-") as work:
        presets = [(mask, None) for mask in (0, *installer_profile.MASKS)]
        presets.append((0, "installed"))
        if draft or network:
            presets.append((4, "draft"))
        if network:
            presets.extend([(3, "manual"), (3, "static")])
        if catalog:
            for label, selection in PRESETS.items():
                mask = sum(1 << installer_profile.CATALOG.index(name) for name in selection)
                presets.append((mask, label))
        if r17:
            presets.append((3, "new-tools"))
        for index, variant in presets:
            choice = installer_profile.personal(index)
            name = "base" if choice == "none" else choice.replace(",", "-")
            names = "" if choice == "none" else choice.replace(",", ", ")
            text = substitute(source, b"personal = [fd, jq]", f"personal = [{names}]".encode())
            if variant == "new-tools":
                name = variant
                full = ", ".join(workstation_uutils.REVIEWED)
                reduced = ", ".join(workstation_uutils.R17_COMMANDS)
                text = substitute(text, f"uutils = [{full}]".encode(), f"uutils = [{reduced}]".encode())
            elif variant in ("manual", "static"):
                name = variant
                text = substitute(text, b"desktop = console", b"desktop = iwc")
                text = substitute(text, b'keyboard = "us,ru"', b'keyboard = "us,de"')
                address = b'["10.0.2.33/24", "10.0.2.2", "10.0.2.3"]' if variant == "static" else b"manual"
                text = substitute(text, b"network = dhcp", b"network = " + address)
            elif variant in PRESETS:
                name = variant
                if variant == "transfer":
                    text = substitute(text, b"language = ru", b"language = en")
            elif variant:
                # Only reviewed, synthetic data. Do not copy a live account.
                name = variant
                text = substitute(text, b"language = ru", b"language = en")
                text = substitute(text, b"utilities = uutils", b"utilities = busybox")
            sources = {**original.sources, "next.nith": text}
            folder = Path(work) / name
            system.write_project(folder, sources)
            compiled = system.compile_project(folder / "next.nith", nith, ninit, engine)
            if variant == "new-tools":
                tools_match = (compiled.tools is not None and workstation_uutils.selected(compiled.tools)
                               == workstation_uutils.R17_COMMANDS)
            else:
                tools_match = compiled.tools == original.tools
            if (compiled.sources != sources or compiled.personal != choice or compiled.units != original.units
                    or compiled.access != original.access or not tools_match):
                raise ValueError(f"unexpected change while compiling {name}")
            yield name, compiled.sources


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def archive(nith, ninit, engine, draft=False, network=False, catalog=False, tools=False, *, r17=False):
    catalog = catalog or tools or r17
    title = (WITH_R17 if r17 else WITH_TOOLS if tools else WITH_CATALOG if catalog
             else WITH_NETWORK if network else WITH_DRAFT if draft else LEGACY)
    files = {"README.ru.md": (DOCS / f"{title}.ru.md").read_bytes()}
    for name, sources in projects(nith, ninit, engine, draft, network, catalog, tools, r17=r17):
        files.update({f"{name}/{path}": raw for path, raw in sources.items()})
    count = 12 + len(PRESETS) if catalog else 12 if network else 10 if draft else 9
    if tools or r17:
        # Keep the previous tools selection alongside the matching transfer example.
        previous = dict(projects(nith, ninit, engine, catalog=True, tools=r17))["transfer"]
        files.update({f"legacy/{path}": raw for path, raw in previous.items()})
        count += 2 if r17 else 1
    if len(files) != 1 + count * len(FILES):
        raise ValueError("incomplete set of projects")
    files["SHA256SUMS"] = "".join(f"{digest(files[key])}  {key}\n" for key in sorted(files)).encode()
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", allowZip64=False) as z:
        for key in sorted(files):
            info = zipfile.ZipInfo(f"{title}/{key}", (2026, 12, 31, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            z.writestr(info, files[key])
    return result.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--r17", action="store_true", help="System r17, six new applets and the r13 transfer")
    mode.add_argument("--tools", action="store_true", help="System r13 and the earlier r12 transfer for comparison")
    mode.add_argument("--catalog", action="store_true", help="System r12 including all local selections")
    mode.add_argument("--network", action="store_true", help="System r10, including manual and fixed IPv4")
    mode.add_argument("--draft", action="store_true", help="include the System r9 export from a personal draft")
    parser.add_argument("--ninit", type=Path, required=True)
    parser.add_argument("--nith", type=Path, default=system.ROOT / "build/nith-host")
    parser.add_argument("--engine", type=Path, default=system.ROOT / "build/access-rattle")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build examples as an ordinary user")
    os.umask(0o077)
    payload = archive(args.nith, args.ninit, args.engine, args.draft, args.network, args.catalog, args.tools,
                      r17=args.r17)
    with tempfile.TemporaryDirectory(dir=args.output.parent, prefix=".presets-") as tmp:
        staged = Path(tmp) / "projects.zip"
        staged.write_bytes(payload)
        staged.chmod(0o400)
        os.link(staged, args.output)
    print(f"{digest(payload)}  {args.output.name}")


if __name__ == "__main__":
    try:
        main()
    except FileExistsError:
        sys.exit("workstation examples: choose a new output file")
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"workstation examples: {error}")
