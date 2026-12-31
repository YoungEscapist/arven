"""Bind the RAM lab's fixed PAM rule and startup graph to the same Nith export."""
import argparse
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

from access_details import SERVICE_PLAN, CONTROLLER_PLAN, DISPATCH
import access_policy
import image

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/console"
ACTION_POLICY = CONFIG / "access-pam.nith"
SERVICE_POLICY = CONFIG / "access-service.nith"
SUDO_POLICY = CONFIG / "access-sudo.nith"
ACTION_PLAN = "07e135151cd92c3eb9f6100c3a67dc065033b03d5b9883df9988c25ef6f0343a"
DIAGNOSTIC = ("permit", 1000, "demo", "root", "/libexec/nixith/identity", "--uid")
DENY_SHELL = ("deny", 1000, "demo", "root", "/bin/sh")
OUTPUTS = {"settings", "services/dispatch", "services/plan", "etc/passwd", "etc/group",
           "etc/hostname", "etc/nixith/access.plan"}


@dataclass(frozen=True)
class Checked:
    proposal: access_policy.Proposal
    services: Path
    accounts: dict
    alternate: bytes | None


def export(source, dest, nith, ninit, accounts):
    image.run(nith, "system", "--no-packages", source, dest)
    paths = {path.relative_to(dest).as_posix() for path in dest.rglob("*") if path.is_file()}
    if paths != OUTPUTS:
        raise ValueError("unexpected files in the diagnostic system export")
    data = {key: (dest / key).read_bytes() for key in paths}
    if (not data["settings"].startswith(b"nith-system-1\nhostname\taccess-test\ninit\tninit\ndesktop\tconsole\n")
            or data["services/dispatch"] != DISPATCH
            or data["etc/hostname"] != b"access-test\n"
            or any(data["etc/" + key] != value for key, value in accounts.items())):
        raise ValueError("unexpected diagnostic account or system settings")
    image.run(ninit, "--check", dest / "services")
    return data


def prepare(work, policy, nith, ninit, engine, *, alternate=False):
    """Take a private copy before evaluation. No caller-supplied action or graph is staged."""
    if not os.getuid() or not os.geteuid():
        raise ValueError("build the diagnostic as an ordinary user")
    expected = {ACTION_POLICY: ACTION_PLAN, SERVICE_POLICY: SERVICE_PLAN, SUDO_POLICY: CONTROLLER_PLAN}
    if policy not in expected or (alternate and policy != ACTION_POLICY):
        raise ValueError("select a bundled diagnostic project")
    source = work / "lab-project"
    (source / "etc").mkdir(parents=True)
    accounts = {name: (CONFIG / "etc" / name).read_bytes() for name in ("passwd", "group")}
    for name, value in accounts.items():
        (source / "etc" / name).write_bytes(value)
    entry = source / "allow.nith"
    original = policy.read_bytes()
    entry.write_bytes(original)
    result = work / "lab-export"
    files = export(entry, result, nith, ninit, accounts)
    plan = files["services/plan"]
    if hashlib.sha256(plan).hexdigest() != expected[policy]:
        raise ValueError("the diagnostic requires its exact service graph")
    proposal = access_policy.verify_policy(files["etc/nixith/access.plan"], engine,
                                           passwd=result / "etc/passwd")
    sudo = policy == SUDO_POLICY
    if (proposal.provider != ("sudo-rs" if sudo else "doas-rs")
            or proposal.rules != ((DIAGNOSTIC,) if sudo else (DENY_SHELL, DIAGNOSTIC))):
        raise ValueError("unexpected diagnostic rule in system export")
    if not sudo:
        deny = source / "deny.nith"
        deny.write_bytes((CONFIG / "access-revoked.nith").read_bytes())
        revoked = access_policy.compile_policy(deny, nith, engine, passwd=result / "etc/passwd")
        if revoked.data != proposal.data.replace(b"\npermit\t", b"\ndeny\t"):
            raise ValueError("the revoked policy must disable only the fixed diagnostic")
        (work / "revoked.plan").write_bytes(revoked.data)
    different = None
    if alternate:
        # Regenerate the test revision from source. Only its oneshot timeout may differ.
        token = b"start_timeout = 4s"
        if original.count(token) != 1 or plan.count(b"\x004000\x00") != 1:
            raise ValueError("unexpected diagnostic timeout")
        other = source / "revision.nith"
        other.write_bytes(original.replace(token, b"start_timeout = 3500ms"))
        changed = export(other, work / "lab-revision", nith, ninit, accounts)
        different = plan.replace(b"\x004000\x00", b"\x003500\x00")
        if changed != {**files, "services/plan": different}:
            raise ValueError("diagnostic revision changed more than the timeout")
    return Checked(proposal, result / "services", accounts, different)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--ninit", type=Path, required=True)
    parser.add_argument("--engine", type=Path, default=access_policy.ORACLE)
    parser.add_argument("--provider", choices=("doas-rs", "sudo-rs"), default="doas-rs")
    args = parser.parse_args()
    policy = SERVICE_POLICY if args.provider == "doas-rs" else SUDO_POLICY
    with tempfile.TemporaryDirectory(prefix="access-plan-") as work:
        project = prepare(Path(work), policy, args.nith, args.ninit, args.engine)
        plan = project.services / "plan"
        print(f"Nith: {policy.name}   ninit: {image.sha(plan)}")
        print(project.proposal.data.decode(), end="")
        print(image.run(args.nith, "commands", "--compiled", plan), end="")
        print(image.run(args.nith, "why", "--compiled", plan, "access-test"), end="")
        print("Verified offline. No guest, PAM session or diagnostic started.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"access lab plan: {error}")
