"""Compile one Workstation project and stage only its checked, reproducible settings."""
from dataclasses import dataclass
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

import access_policy
import image
import workstation_uutils

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "configs/console"
HEADER = re.compile(rb"nith-system-1\nhostname\t([A-Za-z0-9-]{1,63})\ninit\tninit\ndesktop\t(console|iwc)\n")


@dataclass(frozen=True)
class Project:
    defaults: bytes
    units: dict
    sources: dict
    tools: bytes | None
    access: access_policy.Proposal | None

    def install(self, root, role):
        target = root / "etc/nixith"
        if role == "install":
            (target / "install.defaults").write_bytes(self.defaults)
            return
        if role != "system":
            raise ValueError("unknown system role")
        folder = target / "console-units"
        folder.mkdir(mode=0o700)
        for name, data in self.units.items():
            (folder / name).write_bytes(data)
        (target / "console.nith").write_bytes(self.sources["workstation.nith"])
        write_project(target / "system", self.sources)

    def report(self):
        print(self.defaults.decode().rstrip())
        print("services\t" + hashlib.sha256(self.units["plan"]).hexdigest())
        print("access\t" + (self.access.provider if self.access else "none"))
        if self.access:
            for kind, uid, subject, target, *argv in self.access.rules:
                print(f"{kind}\t{uid}\t{subject}\t{target}\t{json.dumps(argv, ensure_ascii=False)}")
        print("uutils\t" + " ".join(workstation_uutils.selected(self.tools) if self.tools else ()))


def write_project(folder, sources):
    folder.mkdir()
    for name, data in sources.items():
        dest = folder / name
        dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(data)


def document(host, desktop, accounts, tools, proposal):
    """Render the checked fields only. Build comments and local paths stay on the host."""
    lines = ["system {", f'    hostname = "{host}"', "    init = ninit", f"    desktop = {desktop}"]
    if accounts:
        lines.append("    etc = " + json.dumps(sorted(accounts)))
    if proposal is not None:
        lines.extend(["    access = {", "        provider = " + proposal.provider])
        for kind in ("permit", "deny"):
            rows = [row[2:] for row in proposal.rules if row[0] == kind]
            if rows:
                lines.append(f"        {kind} = " + json.dumps(rows, ensure_ascii=False))
        lines.append("    }")
    if tools is not None:
        lines.append("    uutils = [" + ", ".join(workstation_uutils.selected(tools)) + "]")
    lines.extend(["}", "", 'import "workstation.nith"', ""])
    return "\n".join(lines).encode()


def export(nith, source, target):
    image.run(nith, "system", "--no-packages", source, target)
    return {entry.relative_to(target).as_posix(): entry.read_bytes()
            for entry in target.rglob("*") if entry.is_file()}


def compile_project(source, nith, ninit, engine):
    if not os.getuid() or not os.geteuid():
        raise ValueError("compile Workstation as an ordinary user")
    with tempfile.TemporaryDirectory(prefix="nith-system-") as work:
        work = Path(work)
        files = export(nith, source, work / "original")
        header = HEADER.match(files["settings"])
        if not header:
            raise ValueError("Workstation requires ninit and desktop = console or iwc")
        host, desktop = (field.decode() for field in header.groups())
        image.run(ninit, "--check", work / "original/services")
        accounts = {}
        for name in ("passwd", "group"):
            if (data := files.get("etc/" + name)) is not None:
                if data != (BASE / "etc" / name).read_bytes():
                    raise ValueError("use the Workstation account templates and set the login in the TUI")
                accounts[name] = data
        tools = files.get("etc/nixith/uutils.plan")
        proposal = None
        if (rules := files.get("etc/nixith/access.plan")) is not None:
            proposal = access_policy.verify_policy(rules, engine)
            if proposal.provider == "sudo-rs":
                raise ValueError("sudo-rs is limited to the separate authentication test VM")
        sources = {"next.nith": document(host, desktop, accounts, tools, proposal),
                   "workstation.nith": (BASE / "workstation.nith").read_bytes(),
                   **{"etc/" + key: value for key, value in accounts.items()}}
        # Never pass extra files, unreviewed boot commands or build comments to
        # the image. Verify the clean project can regenerate every output byte.
        write_project(work / "clean", sources)
        clean = export(nith, work / "clean/next.nith", work / "checked")
        if clean != files:
            raise ValueError("expected the Workstation service graph and only its account files")
        units = {name: files["services/" + name] for name in ("plan", "dispatch")}
        return Project(header.group(), units, sources, tools, proposal)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path)
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--ninit", type=Path, required=True)
    parser.add_argument("--engine", type=Path, default=access_policy.ORACLE)
    args = parser.parse_args()
    compile_project(args.source, args.nith, args.ninit, args.engine).report()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"workstation system: {error}")
