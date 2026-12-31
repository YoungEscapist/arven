"""Prepare the installer's fixed package choices from its verified terminal archive."""
from pathlib import Path
import tempfile

import console_efi
import profile_plan
import universal_guest as guest
import user_pool
from uefi_runtime import SYSTEM

EXTRAS = ("jq", "fd", "tree")
MASKS = range(1, 1 << len(EXTRAS))


def selected(mask):
    return [name for bit, name in enumerate(EXTRAS) if mask & (1 << bit)]


def personal(mask):
    """Match the Nith installer header, independently of the order in the TUI."""
    if mask not in range(1 << len(EXTRAS)):
        raise ValueError("invalid first-login selection")
    return ",".join(sorted(selected(mask))) or "none"


def verify(compiler, src, meta, fd):
    """Compile each choice against the same signed catalogue and service plan as --first-profile."""
    programs = profile_plan.Programs()
    inputs = profile_plan.inspect_target(src, SYSTEM, meta, fd, programs, saved=False)
    drafts = {}
    with tempfile.TemporaryDirectory(prefix="installer-profile-") as tmp:
        work = Path(tmp)
        names, files = profile_plan.trusted_pool(work, SYSTEM, inputs)
        if not set(EXTRAS).issubset(names):
            raise ValueError("the installer needs jq, fd and tree in its offline package pool")
        for mask in MASKS:
            chosen = selected(mask)
            optional = [name for name in EXTRAS if name not in chosen]
            packages = 'packages "catalog.lock" "native" [' + ", ".join((*user_pool.INITIAL, *chosen)) + "]"
            if optional:
                packages += " optional [" + ", ".join(optional) + "]"
            body = packages.encode() + b"\n\n" + inputs[profile_plan.SERVICES]
            folder = work / str(mask)
            folder.mkdir(mode=0o700)
            (folder / "catalog.lock").write_bytes(inputs[profile_plan.AVAILABLE])
            profile_plan.transition(folder, compiler, SYSTEM, inputs, files, body, programs, require_programs=True)
            lock = (folder / "export/nit.lock").read_bytes()
            if guest.selection(lock, SYSTEM)[2] != sorted((*user_pool.INITIAL, *chosen)):
                raise ValueError(f"unexpected packages for installer option {mask}")
            drafts[mask] = body
    return drafts


def stage(root, role, first, *, extras):
    """Install root-owned sources for review. Only the installed system needs the variants."""
    if role not in ("system", "install") or set(extras) != set(MASKS):
        raise ValueError("incomplete installer profile choices")
    config = root / "etc/nixith"
    if first is not None:
        source = config / "first-profile.nith"
        source.write_bytes(first.body)
        source.chmod(0o444)
    if role == "system":
        folder = config / "first-extras"
        folder.mkdir(mode=0o755)
        for mask in MASKS:
            source = folder / f"{mask}.nith"
            source.write_bytes(extras[mask])
            source.chmod(0o444)
        console_efi.script(root, "boot/console-install/first-review", "bin/first-review")
