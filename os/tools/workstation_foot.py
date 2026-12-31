"""Bundle the trusted host foot and its runtime for the workstation."""
from pathlib import Path
import shutil

if __package__:
    from . import image
else:
    import image


ASSETS = Path(__file__).resolve().parents[1] / "boot/workstation"
FOOT = Path("/run/current-system/sw/bin/foot")
FONT = "DejaVu Sans Mono"


def dependency_file(package: Path, relative: str) -> Path:
    references = image.run("nix-store", "--query", "--references", package).splitlines()
    matches = [Path(path) / relative for path in references if (Path(path) / relative).is_file()]
    if len(matches) != 1:
        raise ValueError(f"expected exactly one {relative} in the references of {package}")
    return matches[0]


def install(root: Path, source: Path, destination: str, mode: int = 0o644) -> None:
    target = root / destination
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    target.chmod(mode)


def stage(root: Path) -> None:
    binary = FOOT.resolve(strict=True)
    if not binary.is_relative_to("/nix/store"):
        raise ValueError(f"expected the system foot in the Nix store: {binary}")

    image.trusted_program(root, binary, "libexec/foot", runtime="foot")
    # Use the executable's private RPATH for transitive dependencies as well.
    libraries = sorted((root / "lib/foot").iterdir())
    for library in libraries:
        if image.run("patchelf", "--print-rpath", library).strip():
            image.run("patchelf", "--remove-rpath", library)
    image.run("strip", "--strip-unneeded", root / "libexec/foot", *libraries)

    for name in ("foot", "foot-direct"):
        data = f"share/terminfo/f/{name}"
        install(root, dependency_file(binary.parents[1], data), f"usr/{data}")

    interpreter = Path(image.run("patchelf", "--print-interpreter", binary).strip())
    locale = interpreter.resolve(strict=True).parents[1] / "lib/locale/C.utf8"
    shutil.copytree(locale, root / "lib/foot/locale/C.utf8", dirs_exist_ok=True)
    # A Compose table supplies dead keys independently of the compositor's keymap.
    xkbcommon = dependency_file(binary.parents[1], "lib/libxkbcommon.so.0")
    compose = "share/X11/locale/en_US.UTF-8/Compose"
    install(root, dependency_file(xkbcommon.parents[1], compose), f"usr/{compose}")

    font = Path(image.run("fc-match", "-f", "%{file}", FONT))
    if font.name != "DejaVuSansMono.ttf" or not font.is_file():
        raise ValueError(f"expected the {FONT} regular font, got {font}")
    install(root, font, f"usr/share/fonts/truetype/{font.name}")
    install(root, ASSETS / "foot-fonts.conf", "etc/fonts/fonts.conf")
    install(root, ASSETS / "foot.ini", "etc/xdg/foot/foot.ini")
    install(root, ASSETS / "foot", "bin/foot", 0o755)
