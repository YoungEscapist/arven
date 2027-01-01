"""Checked, offline Nix inputs for the small programs in the Arven initramfs."""
import argparse
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import subprocess as sp

import image


@dataclass(frozen=True)
class PinnedProgram:
    label: str
    store_env: str
    inputs: dict[str, tuple[str, int, str]]

    @property
    def name(self):
        return self.label.lower()

    @property
    def local(self):
        return Path(__file__).resolve().parents[1] / "build" / (self.name + "-inputs")

    def artifacts(self):
        default = self.local / "nix/store"
        store = Path(os.environ.get(self.store_env, default if default.is_dir() else "/nix/store"))
        return {name: store / output / ("bin" if name == self.name else "lib") / name
                for name, (output, _, _) in self.inputs.items()}

    def verified(self, name, path):
        _, size, digest = self.inputs[name]
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError as error:
            raise ValueError(f"missing {self.label} input {name}, run make {self.name}-inputs") from error
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                raise ValueError(f"invalid {self.label} input: {name}")
            data = stream.read(size + 1)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"wrong {self.label} input digest: {name}")
        return data

    def stage(self, root):
        """Patch only a private copy, without running the guest program or ldd."""
        runtime = root / "lib" / self.name
        runtime.mkdir()
        program = root / "bin" / self.name
        for name, path in self.artifacts().items():
            target = program if name == self.name else runtime / name
            data = self.verified(name, path)
            with target.open("xb") as out:
                out.write(data)
            target.chmod(0o755)
        image.run("patchelf", "--set-interpreter", f"/lib/{self.name}/ld-linux-x86-64.so.2",
                  "--force-rpath", "--set-rpath", f"/lib/{self.name}", program)

    def main(self):
        parser = argparse.ArgumentParser(description=f"Prepare the {self.label} runtime.", allow_abbrev=False)
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--check", action="store_true", help="check the offline build inputs")
        mode.add_argument("--fetch", action="store_true", help="copy signed Nix outputs into build/" + self.local.name)
        args = parser.parse_args()
        if not os.getuid() or not os.geteuid():
            parser.error("prepare Workstation inputs as an ordinary user")
        if args.fetch:
            if self.store_env in os.environ:
                parser.error(f"--fetch uses build/{self.local.name}. Unset {self.store_env} or use --check")
            self.local.mkdir(parents=True, mode=0o700, exist_ok=True)
            local = "local?root=" + str(self.local.resolve(strict=True))
            nix = ["nix", "--extra-experimental-features", "nix-command", "--option", "require-sigs", "true"]
            outputs = sorted({"/nix/store/" + item[0] for item in self.inputs.values()})
            package = "/nix/store/" + self.inputs[self.name][0]
            sp.run([*nix, "copy", "--from", "https://cache.nixos.org", "--to", local, package], check=True)
            sp.run([*nix, "store", "verify", "--store", local, "--sigs-needed", "1", *outputs], check=True)
        for name, path in self.artifacts().items():
            self.verified(name, path)
            print("Verified", name)
