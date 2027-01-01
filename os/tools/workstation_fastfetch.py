"""Add Fastfetch and the Arven terminal logo to manual live and installed systems."""
from pathlib import Path
import shutil
import subprocess as sp
import sys

from workstation_inputs import PinnedProgram

ASSETS = Path(__file__).resolve().parents[1] / "configs/fastfetch"
PACKAGE = "m2j4ic7f07xspg966wqp24v6n84amr4i-fastfetch-unwrapped-2.71.0"
GLIBC = "754mnxiiif3q5jm5qvczm0a0d50bp9zf-glibc-2.44-57"
PROGRAM = PinnedProgram("Fastfetch", "ARVEN_FASTFETCH_STORE", {
    "fastfetch": (PACKAGE, 3413856, "a506c3abc75e2924b26137d1469e86c5ecae78f77bfa1ea2f1765865e5e3b314"),
    "ld-linux-x86-64.so.2": (GLIBC, 276216, "e552ba02e2e6bae5541f777cab10ad3e815c98a19cc89f9df5742f172cdcdf81"),
    "libc.so.6": (GLIBC, 2470424, "757331e6de8bbdc99862c63d9f5566228f317fef056d62937c7477ffb4b953e5"),
    "libm.so.6": (GLIBC, 1283232, "d493e03fe52ce537a6a6524460ed599591a137df0e3153e71f3432059a963111"),
    "libdl.so.2": (GLIBC, 15688, "4d4bee5cdc9b04ab3f2bcb0d6430717b754001828aa33ce23fe122d0c95ee144"),
})


def stage(root):
    PROGRAM.stage(root)
    target = root / "etc/xdg/fastfetch"
    target.mkdir(parents=True)
    for name in ("config.jsonc", "arven.txt"):
        shutil.copyfile(ASSETS / name, target / name)
        (target / name).chmod(0o644)


if __name__ == "__main__":
    try:
        PROGRAM.main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"workstation-fastfetch: {error}")
