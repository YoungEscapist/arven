"""Compile one Workstation project and stage only its checked, reproducible settings."""
from dataclasses import dataclass
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

import access_policy
import image
import installer_profile
import installer_settings
import workstation_uutils

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "configs/console"
HEADER = re.compile(rb"nith-system-([12])\nhostname\t([A-Za-z0-9-]{1,63})\ninit\tninit\ndesktop\t(console|iwc)\n")
FIELDS = ("language", "locale", "timezone", "keyboard", "network", "utilities", "shell", "personal")


def static_ipv4(value):
    """Match network/ipv4.rs and the Nith parser. Never echo a bad address."""
    if not value.startswith("static "):
        return False
    try:
        host, gateway, dns = value[7:].split(" ")
        address, prefix = host.split("/")
        if not re.fullmatch(r"[1-9]|[12][0-9]|30", prefix):
            return False
        ips = [ipaddress.IPv4Address(field) for field in (address, gateway, dns)]
        if any(ip.packed[0] == 0 or ip.packed[0] >= 224 or ip.is_loopback or ip.is_link_local for ip in ips):
            return False
        net = ipaddress.IPv4Network(host, strict=False)
        return (ips[0] != ips[1] and ips[1] in net
                and all(ip not in (net.network_address, net.broadcast_address) for ip in ips))
    except ValueError:
        return False


def defaults(settings):
    """Allow only the wizard's own catalog choices, in the order emitted by Nith."""
    header = HEADER.match(settings)
    if not header:
        raise ValueError("Workstation requires ninit and desktop = console or iwc")
    version, host, desktop = (field.decode() for field in header.groups())
    if host.startswith("-") or host.endswith("-"):
        raise ValueError("invalid Workstation host name")
    offset = header.end()
    choices = {}
    while settings.startswith(b"setup\t", offset):
        end = settings.find(b"\n", offset)
        parts = settings[offset:end].decode("ascii").split("\t")
        if end < 0 or len(parts) != 3 or parts[1] not in FIELDS or parts[1] in choices:
            raise ValueError("invalid installer setting")
        _, key, value = parts
        if key == "timezone":
            catalog = installer_settings.catalog()[1]
        elif key in ("locale", "keyboard"):
            name = "locales.txt" if key == "locale" else "keymaps.txt"
            catalog = (ROOT / "console_install" / name).read_text(encoding="ascii").splitlines()
            if key == "locale":
                catalog.append("C.UTF-8")
        elif key == "network" and static_ipv4(value):
            catalog = (value,)
        elif key == "utilities":
            catalog = ("uutils", "busybox")
        elif key == "shell":
            catalog = ("brush", "busybox")
        elif key == "personal":
            catalog = tuple(installer_profile.personal(mask) for mask in (0, *installer_profile.ALL_MASKS))
        else:
            catalog = ("ru", "en") if key == "language" else ("manual", "dhcp")
        if value not in catalog:
            raise ValueError(f"unsupported Workstation {key}")
        choices[key] = value
        offset = end + 1
    if ((version == "2") != bool(choices) or list(choices) != [k for k in FIELDS if k in choices]
            or (settings[offset:] and not settings.startswith(b"exec\t", offset))):
        raise ValueError("invalid installer header")
    return settings[:offset], host, desktop, choices


@dataclass(frozen=True)
class Project:
    defaults: bytes
    units: dict
    sources: dict
    tools: bytes | None
    access: access_policy.Proposal | None
    personal: str | None
    shell: str | None = None

    def install(self, root, role):
        target = root / "etc/nixith"
        if role == "install":
            (target / "install.defaults").write_bytes(self.defaults)
            return
        if role != "system":
            raise ValueError("unknown system role")
        catalog = workstation_uutils.catalog(self.tools)
        if self.personal is not None:
            (target / "personal.default").write_text(self.personal + "\n", encoding="ascii")
        folder = target / "console-units"
        folder.mkdir(mode=0o700)
        for name, data in self.units.items():
            (folder / name).write_bytes(data)
        (target / "console.nith").write_bytes(self.sources["workstation.nith"])
        write_project(target / "system", self.sources)
        # Keep the original entry available for consumers of the v1 project format.
        canonical = {("system.rune" if name == "next.nith" else name): data
                     for name, data in self.sources.items()}
        write_project(root / "etc/arven", canonical)
        (target / "uutils.available").write_text("".join(
            name + "\n" for name in catalog), encoding="ascii")

    def report(self):
        lines = self.defaults.decode().rstrip().splitlines()
        for line in lines:
            print("setup\tnetwork\tstatic" if line.startswith("setup\tnetwork\tstatic ") else line)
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


def document(host, desktop, accounts, tools, proposal, choices):
    """Render the checked fields only. Build comments and local paths stay on the host."""
    lines = ["system {", f'    hostname = "{host}"', "    init = ninit", f"    desktop = {desktop}"]
    if choices:
        lines.append("    setup = {")
        for key, value in choices.items():
            if key == "network" and static_ipv4(value):
                token = json.dumps(value[7:].split(" "))
            elif key == "personal":
                token = "[]" if value == "none" else "[" + ", ".join(value.split(",")) + "]"
            else:
                token = value if key in ("language", "network", "utilities", "shell") else json.dumps(value)
            lines.append(f"        {key} = {token}")
        lines.append("    }")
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
        header, host, desktop, choices = defaults(files["settings"])
        image.run(ninit, "--check", work / "original/services")
        accounts = {}
        for name in ("passwd", "group"):
            if (data := files.get("etc/" + name)) is not None:
                if data != (BASE / "etc" / name).read_bytes():
                    raise ValueError("use the Workstation account templates and set the login in the TUI")
                accounts[name] = data
        tools = files.get("etc/nixith/uutils.plan")
        if choices.get("utilities") == "uutils" and not (tools and workstation_uutils.selected(tools)):
            raise ValueError("setup.utilities = uutils requires a nonempty system.uutils selection")
        proposal = None
        if (rules := files.get("etc/nixith/access.plan")) is not None:
            proposal = access_policy.verify_policy(rules, engine)
            if proposal.provider == "sudo-rs":
                raise ValueError("sudo-rs is limited to the separate authentication test VM")
        sources = {"next.nith": document(host, desktop, accounts, tools, proposal, choices),
                   "workstation.nith": (BASE / "workstation.nith").read_bytes(),
                   **{"etc/" + key: value for key, value in accounts.items()}}
        # Never pass extra files, unreviewed boot commands or build comments to
        # the image. Verify the clean project can regenerate every output byte.
        write_project(work / "clean", sources)
        clean = export(nith, work / "clean/next.nith", work / "checked")
        if clean != files:
            raise ValueError("expected the Workstation service graph and only its account files")
        units = {name: files["services/" + name] for name in ("plan", "dispatch")}
        return Project(header, units, sources, tools, proposal, choices.get("personal"), choices.get("shell"))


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
