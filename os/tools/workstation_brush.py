"""Stage the pinned, signed Nixpkgs Brush closure without depending on the host's ldd."""
from pathlib import Path
import subprocess as sp

from workstation_inputs import PinnedProgram

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "boot/workstation"
# Same nixpkgs revision as nit, 1fbe61b5b2777efca71359c92e61e1a638760997.
PACKAGE = "3k5ddbmimwck5jsqd2p1061v848d4jk3-brush-0.5.0"
GLIBC = "fnbham638axrrfpkmkhrmkhs50d76cyh-glibc-2.44-79"
# Use the actual output, not the absolute symlink from gcc-16.2.0-lib.
GCC = "i2fnvbk2zf0ja5aqqg18gygfkv001y9m-gcc-16.2.0-libgcc"
INPUTS = {
    "brush": (PACKAGE, 9123800, "c004cea39c2c7e457c2c42f774dcf387e9b64c2bc517522c473d9d03dd4edc89"),
    "ld-linux-x86-64.so.2": (GLIBC, 276216, "b1630e5b24394e68ea8cf8b970e24ec976f9332e5a42adbc2ce4e142bb70731f"),
    "libc.so.6": (GLIBC, 2470384, "212f957cf3f182ada5d606c4105cf1775b21a3c0481adcb6e13374bc72b8747c"),
    "libm.so.6": (GLIBC, 1283232, "2c22a167a8bd16ef1bfe9572090a59df894796f5b94a5d5095cadf6877097206"),
    "libgcc_s.so.1": (GCC, 201560, "e80a9d87e1a0b8249700f459767b257b01969c79bee3c8fb15e35e1e9c4da055"),
}

PROGRAM = PinnedProgram("Brush", "NIXITH_BRUSH_STORE", INPUTS)
artifacts = PROGRAM.artifacts
verified = PROGRAM.verified


def replace(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise ValueError(f"unexpected shell setting in {path.name}")
    path.write_text(text.replace(before, after))


def stage_runtime(root):
    """Include the verified shell without installing any account startup scripts."""
    PROGRAM.stage(root)
    (root / "etc/shells").write_text("/bin/sh\n/bin/brush\n")


def stage(root):
    stage_runtime(root)
    environment = (ASSETS / "brush-environment").read_text()
    # The normal /run/user/1000 is a persistent bind mount. Keep command
    # history private to this boot, separate from the profile and the home.
    replace(root / "bin/prepare-user", "busybox mkfifo -m 0200 /run/logout\n",
            'if ! test -f /run/safe-profile; then\n'
            '    busybox mkdir -m 0700 /run/brush\n'
            '    busybox chown 1000:1000 /run/brush\n'
            'fi\n'
            'busybox mkfifo -m 0200 /run/logout\n')
    for name in ("console", "user-session"):
        replace(root / "bin" / name, 'cd "$HOME"\n', 'cd "$HOME"\n' + environment)
    replace(root / "bin/console", "exec /bin/sh -i\n", (ASSETS / "brush-console").read_text())
    # Foot has no power-off trap. Its exit closes a window, not the session.
    replace(root / "bin/desktop", "export ENV=/bin/desktop-interactive\n", "unset ENV\n")
    foot = root / "etc/xdg/foot/foot.ini"
    replace(foot, "shell=/bin/sh -i\n",
            "shell=/bin/brush --noprofile --no-config --rcfile /bin/desktop-interactive -i\n")
    replace(foot, "ENV=/bin/desktop-interactive\n",
            "SHELL=/bin/brush\nHISTFILE=/run/brush/foot.history\n")
    for name in ("interactive", "desktop-interactive"):
        with (root / "bin" / name).open("ab") as rc:
            rc.write((ASSETS / "brush-rc").read_bytes())


if __name__ == "__main__":
    import sys

    try:
        PROGRAM.main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"workstation-brush: {error}")
