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
# The first three bits are persisted by previous installers.
CATALOG = (*EXTRAS, "file", "fzf", "hyperfine", "micro", "which")
ALL_MASKS = range(1, 1 << len(CATALOG))


def selected(mask):
    if type(mask) is not int or not 0 <= mask < 1 << len(CATALOG):
        raise ValueError("invalid first-login selection")
    return [name for bit, name in enumerate(CATALOG) if mask & (1 << bit)]


def personal(mask):
    """Match the Nith installer header, independently of the order in the TUI."""
    return ",".join(sorted(selected(mask))) or "none"


def verify(compiler, src, meta, fd, *, workstation=False):
    """Compile each choice against the same signed catalogue and service plan as --first-profile."""
    programs = profile_plan.Programs()
    inputs = profile_plan.inspect_target(src, SYSTEM, meta, fd, programs, saved=False)
    drafts = {}
    with tempfile.TemporaryDirectory(prefix="installer-profile-") as tmp:
        work = Path(tmp)
        names, files = profile_plan.trusted_pool(work, SYSTEM, inputs)
        if not set(CATALOG if workstation else EXTRAS).issubset(names):
            raise ValueError("the installer needs all selectable programs in its offline package pool")
        for mask in (ALL_MASKS if workstation else MASKS):
            chosen = selected(mask)
            # Preserve the seven earlier drafts byte for byte.
            names_for_draft = EXTRAS if mask in MASKS else CATALOG
            optional = [name for name in names_for_draft if name not in chosen]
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


def stage(root, role, first, *, extras, workstation=False):
    """Install root-owned sources for review. Only the installed system needs the variants."""
    masks = ALL_MASKS if workstation else MASKS
    if role not in ("system", "install") or set(extras) != set(masks):
        raise ValueError("incomplete installer profile choices")
    config = root / "etc/nixith"
    if first is not None:
        source = config / "first-profile.nith"
        source.write_bytes(first.body)
        source.chmod(0o444)
    if role == "system":
        folder = config / "first-extras"
        folder.mkdir(mode=0o755)
        for mask in masks:
            source = folder / f"{mask}.nith"
            source.write_bytes(extras[mask])
            source.chmod(0o444)
        console_efi.script(root, "boot/console-install/first-review", "bin/first-review")
