"""Bundle the trusted, locally built compositor and its actual client test."""
import os
from pathlib import Path
import shutil
import subprocess as sp


def bundle(profile, root, local, binary, run):
    env = os.environ
    source = local / "desktop"
    executable = Path(env[{"iwc": "IWC", "dwr-rattle": "DWR_RATTLE"}[profile]])
    if profile == "dwr-rattle" and b".rattle.imports" not in executable.read_bytes():
        raise ValueError("the DWR test requires the Rattle build")
    binary(root, executable, "bin/compositor", runtime="compositor")
    shutil.copy(source / "prepare", root / "bin/prepare-session")
    shutil.copytree(Path(env["XKB_ROOT"]).resolve(), root / "lib/xkb", symlinks=True)
    (root / "lib/cursors").mkdir()
    if env.get("XCURSOR_ROOT"):
        shutil.copytree(Path(env["XCURSOR_ROOT"]) / "cursors",
                        root / "lib/cursors/default/cursors", symlinks=True)
    work = root.parent
    for target, name in (("client-header", "xdg.h"), ("private-code", "xdg.c")):
        run(env["WAYLAND_SCANNER"], target, env["XDG_SHELL"], work / name)
    probe = work / "probe-client"
    lib = env["WAYLAND_LIB"]
    sp.run([env.get("CC", "cc"), "-O2", "-Wall", "-Wextra", "-Werror",
            "-I", work, "-I", env["WAYLAND_INCLUDE"], source / "probe.c", work / "xdg.c",
            "-L", lib, "-Wl,-rpath," + lib, "-lwayland-client", "-o", probe],
           check=True, timeout=30)
    binary(root, probe, "bin/wayland-probe", runtime="probe")
