"""Verify a single opt-in first-login profile against the exact installer base."""
from dataclasses import dataclass
import hashlib
import os
import subprocess as sp
import tempfile
from pathlib import Path

import home_vm
import image
import local_index
import profile_plan
import uefi_runtime as vm


@dataclass(frozen=True)
class Profile:
    body: bytes
    plan: tuple[str, ...]

    @property
    def metadata(self):
        return {"sha256": hashlib.sha256(self.body).hexdigest(),
                "bytes": len(self.body), "activation": "review"}

    def describe(self):
        print(f"First login · review as demo · SHA-256 {self.metadata['sha256']}")
        print(*self.plan, sep="\n", flush=True)


def read(path):
    if any(key in os.environ for key in local_index.OVERRIDES):
        raise ValueError("unset explicit catalogue overrides for a first-login profile")
    body = home_vm.read_draft(path)
    # The user can read this text on a real serial console before activation.
    if any(ch not in "\t\n" and not ch.isprintable() for ch in body.decode().replace("\r\n", "\n")):
        raise ValueError("expected printable Nith text without terminal controls")
    return body


def verify(body, compiler, archive, meta, fd):
    programs = profile_plan.Programs()
    inputs = profile_plan.inspect_target(archive, vm.SYSTEM, meta, fd, programs, saved=False)
    with tempfile.TemporaryDirectory(prefix="first-profile-") as tmp:
        folder = Path(tmp)
        names, files = profile_plan.trusted_pool(folder, vm.SYSTEM, inputs)
        source = folder / "requested.nith"
        source.write_bytes(body)
        source.chmod(0o600)
        try:
            roles = image.run(compiler, "requests", "--user", "--roles", source).splitlines()
            requested = {row.split("\t")[0] for row in roles}
            missing = sorted(requested - set(names))
            if missing:
                raise ValueError("missing from this installer: " + ", ".join(missing))
            lines = profile_plan.transition(folder, compiler, vm.SYSTEM, inputs, files, body, programs,
                                           require_programs=True)
        except sp.CalledProcessError as error:
            raise ValueError("first-login Nith profile could not be compiled or verified") from error
    return Profile(body, tuple(lines))
