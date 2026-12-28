"""Prepare the guest-only snd-dummy probe for an existing newc overlay."""
import lzma
import os
from pathlib import Path
import re
import shutil
import subprocess as sp


def prepare(root, version):
    """Populate root/bench. Do not execute probe or load modules on the host."""
    if not re.fullmatch(r"7\.4\.[0-9]+(?:[-+][A-Za-z0-9._+-]+)?", version):
        raise ValueError(f"expected a Linux 7.4 release, got {version!r}")
    source = Path(__file__).resolve().parent
    target = Path(root) / "bench"
    target.mkdir(parents=True, exist_ok=True)
    base = Path(os.environ.get("MODULES", "/run/current-system/kernel-modules/lib/modules")) / version
    builtin = set((base / "modules.builtin").read_text().splitlines())
    drivers = []
    for path in ("soundcore", "core/snd", "core/snd-timer", "core/snd-pcm", "drivers/snd-dummy"):
        mod = f"kernel/sound/{path}.ko"
        if mod in builtin:
            continue
        raw = base / mod
        data = raw.read_bytes() if raw.is_file() else lzma.decompress((base / (mod + ".xz")).read_bytes())
        if b"vermagic=" + version.encode() + b" " not in data:
            raise ValueError(f"wrong ALSA driver version: {mod}")
        name = Path(path).name.replace("-", "_")
        (target / (name + ".ko")).write_bytes(data)
        drivers.append(name + "\n")
    (target / "audio-modules").write_text("".join(drivers))
    (target / "audio-release").write_text(version + "\n")
    shutil.copyfile(source / "audio-setup.sh", target / "audio-setup")
    # Compile a Linux UAPI client with a private guest loader and libc.
    # No ldd or AV/audio library probes are needed.
    cc = os.environ.get("CC", "cc")
    runtime = target / "audio-lib"
    runtime.mkdir()
    for name in ("libc.so.6", "ld-linux-x86-64.so.2"):
        path = Path(sp.check_output([cc, "-print-file-name=" + name], text=True, timeout=10).strip())
        if not path.is_absolute() or not path.is_file():
            raise ValueError(f"missing compiler runtime file: {name}")
        shutil.copyfile(path, runtime / name)
        (runtime / name).chmod(0o755)
    binary = target / "audio"
    sp.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
            source / "audio.c", "-o", binary], check=True, timeout=30)
    sp.run(["patchelf", "--set-interpreter", "/bench/audio-lib/ld-linux-x86-64.so.2",
            "--set-rpath", "/bench/audio-lib", binary], check=True, timeout=10)
