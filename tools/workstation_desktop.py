"""Build the single-seat IWC desktop for the installed Linux 7.4 workstation."""
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

import console_efi
import diagnostic_input
import image
import workstation_foot

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / "boot/workstation"
SOURCE = ROOT / "desktop"
CAIRO_INCLUDE = "/nix/store/x07z669vb6piavf56c85ghhi2s3b6srk-cairo-1.18.6-dev/include/cairo"
CAIRO_LIB = "/nix/store/xczxw5b4id054yzma9s89wk0pbc1l28s-cairo-1.18.6/lib"


def build(work, name, *args):
    dest = work / name
    sp.run([os.environ.get("CC", "cc"), "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
            "-Wl,--build-id=none", "-s", *args, "-o", dest], check=True, timeout=60)
    return dest


def clients(work):
    env = os.environ
    layer = ROOT.parent / "iwc/protocols/wlr-layer-shell-unstable-v1.xml"
    for name, xml in (("layer", env.get("LAYER_SHELL", layer)), ("xdg", env["XDG_SHELL"])):
        for mode, suffix in (("client-header", ".h"), ("private-code", ".c")):
            sp.run([env["WAYLAND_SCANNER"], mode, xml, work / (name + suffix)],
                   check=True, timeout=15)
    cairo = env.get("CAIRO_LIB", CAIRO_LIB)
    xkb = env.get("XKB_LIB", "/nix/store/2crlnsk5l7xhmig18drssz3n1hfvk3x5-libxkbcommon-1.13.2/lib")
    headers = env.get("XKB_INCLUDE", "/nix/store/k2jdhifv92kxk5gsl5b8pjfhx4ihrsk7-libxkbcommon-1.13.2-dev/include")
    common = ["-I", work, "-I", env["WAYLAND_INCLUDE"], "-I", env.get("CAIRO_INCLUDE", CAIRO_INCLUDE),
              work / "xdg.c", "-L", env["WAYLAND_LIB"], "-Wl,-rpath," + env["WAYLAND_LIB"],
              "-L", cairo, "-Wl,-rpath," + cairo, "-lwayland-client", "-lcairo", "-lm"]
    yield build(work, "desk-panel", SOURCE / "panel.c", work / "layer.c", *common)
    yield build(work, "desk-files", SOURCE / "files.c", "-I", headers, *common,
                "-L", xkb, "-Wl,-rpath," + xkb, "-lxkbcommon")


def include(root, binary, dest, runtime):
    image.trusted_program(root, binary, dest, runtime=runtime)
    for lib in sorted((root / "lib" / runtime).iterdir()):
        if image.run("patchelf", "--print-rpath", lib).strip():
            image.run("patchelf", "--remove-rpath", lib)


def stage(root):
    diagnostic_input.stage_modules(root, image.modules, "display", {"drivers/gpu/drm/tiny/bochs": ()},
                                   diagnostic_input.MAX_MODULE)
    include(root, Path(os.environ["IWC"]), "bin/iwc", "compositor")
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        image.trusted_program(root, build(work, "desk-vt", SOURCE / "session.c"),
                              "bin/desk-vt", runtime="installed")
        for client in clients(work):
            include(root, client, "bin/" + client.name, client.name.removeprefix("desk-"))
    workstation_foot.stage(root)
    editor = Path(os.environ.get("DESK_EDITOR", "/run/current-system/sw/bin/nano")).resolve(strict=True)
    include(root, editor, "libexec/nano", "editor")
    linux = workstation_foot.dependency_file(editor.parents[1], "share/terminfo/l/linux")
    workstation_foot.install(root, linux, "usr/share/terminfo/l/linux")
    console_efi.script(root, BOOT / "nano", "bin/nano")
    libinput = [Path(row.split(" => ")[1].split()[0]) for row in image.run(
        "ldd", os.environ["IWC"]).splitlines() if row.lstrip().startswith("libinput.so.")]
    if len(libinput) != 1:
        raise ValueError("the workstation requires an IWC build with libinput")
    quirks = libinput[0].resolve().parents[1] / "share/libinput"
    if not any(quirks.glob("*.quirks")):
        raise ValueError("missing libinput device quirks")
    shutil.copytree(quirks, root / "usr/share/libinput")
    shutil.copytree(Path(os.environ["XKB_ROOT"]).resolve(), root / "lib/xkb", symlinks=True)
    cursors = root / "lib/cursors/default/cursors"
    cursors.mkdir(parents=True)
    theme = Path(os.environ.get("DESK_CURSORS", "/run/current-system/sw/share/icons/Bibata-Modern-Ice"))
    for name in ("left_ptr", "xterm", "hand2", "grabbing", "move", "bottom_right_corner"):
        shutil.copyfile(theme / "cursors" / name, cursors / name)
    for name, source in {"default": "left_ptr", "pointer": "hand2", "text": "xterm",
                         "all-scroll": "move", "se-resize": "bottom_right_corner"}.items():
        (cursors / name).symlink_to(source)
    for name in ("desktop", "desk-prepare", "desk-action"):
        console_efi.script(root, BOOT / name, "bin/" + name)
    shutil.copyfile(BOOT / "iwc.lua", root / "etc/nixith/iwc.lua")
    # IWC 0.4 has fixed executable names for its default keybindings.
    shortcuts = root / "lib/iwc-shortcuts"
    shortcuts.mkdir()
    (shortcuts / "ghostty").symlink_to("/bin/foot")
    console_efi.script(root, BOOT / "launcher", "lib/iwc-shortcuts/iwc-desktop")
    prepare = root / "bin/prepare-user"
    prepare.write_text(prepare.read_text().replace(
        "trap - EXIT\n", "/bin/desk-prepare >/run/desk-prepare.log 2>&1 || echo 'Text mode only.'\ntrap - EXIT\n"))
    console = root / "bin/console"
    console.write_text(console.read_text().replace(
        "echo 'Help       commands", "test ! -d /run/desk || echo 'Graphics   desktop   (F12 returns here)'\n"
        "echo 'Help       commands").replace(
        "exec /bin/sh -i\n", "if test -d /run/desk && test \"$(busybox cat /sys/class/dmi/id/product_name "
        "2>/dev/null)\" = NixithDesktop; then\n    /bin/desktop || :\nfi\nexec /bin/sh -i\n"))


def interactive(root, guide):
    extra = guide.replace(b"Recovery   ", b"Graphics   desktop   (F12 to return to the text console)\nRecovery   ")
    # Closing one graphical terminal must keep the console and other windows open.
    prefix = (ROOT / "boot/user/interactive").read_bytes().split(b"commands() {")[0]
    aliases = prefix[prefix.index(b"for _tool in "):]
    (root / "bin/desktop-interactive").write_bytes(
        b"export PATH=/bin:/run/user/1000/nit/profile/bin PS1='nixith> ' TERMINFO=/usr/share/terminfo\n" + aliases + extra)
    return extra
