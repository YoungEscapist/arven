"""Locate trusted local inputs and launch a checked generation."""
import os
from pathlib import Path
import subprocess as sp
import sys

root = Path(__file__).resolve().parents[1]


def local_tools():
    """Use optional, local build inputs. Never evaluate code from a Nith project."""
    tools = root / "build/bin"
    if tools.is_dir():
        os.environ["PATH"] = os.environ.get("PATH", os.defpath) + os.pathsep + str(tools)
    for name in ("BUSYBOX", "IWC", "DWR_RATTLE", "WAYLAND_SCANNER", "WAYLAND_INCLUDE",
                 "WAYLAND_LIB", "XKB_ROOT", "XDG_SHELL", "XCURSOR_ROOT"):
        link = root / "build/inputs" / name
        if name not in os.environ and link.is_symlink() and link.exists():
            os.environ[name] = str(link.resolve())


def launch(directory, network, *, temporary):
    argv = [sys.executable, root / "tools/console.py", directory]
    if network:
        argv.append("--network")
    sys.stdout.flush()
    if temporary:
        return sp.run(argv).returncode
    os.execv(sys.executable, argv)
