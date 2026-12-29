#!/usr/bin/env python3
"""Stage the optional serial transport without changing an existing user VM."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile

import arm64
import arm64_runtime as arm
import image
import vm_diff
import vm_runtime as x86


X86 = "x86_64-linux"


def program(client, layer, native, *, name="home"):
    dest = layer / "bin" / name
    if not stat.S_ISREG(client.lstat().st_mode) or not os.access(client, os.X_OK):
        raise ValueError(f"expected a compiled guest client: {client}")
    shutil.copyfile(client, dest)
    dest.chmod(0o755)
    if native:
        arm64.arm_elf(dest)
        loader = "ld-linux-aarch64.so.1"
        allowed = set(arm64.libraries)
    else:
        loader = "ld-linux-x86-64.so.2"
        allowed = {loader, "libsodium.so.26", "libc.so.6", "libgcc_s.so.1", "libpthread.so.0"}
        if name == "nit":
            allowed.add("libzstd.so.1")
        if Path(image.run("patchelf", "--print-interpreter", dest).strip()).name != loader:
            raise ValueError("unexpected client architecture")
        image.run("patchelf", "--set-interpreter", "/lib/nixith/" + loader,
                  "--force-rpath", "--set-rpath", "/lib/nixith", dest)
    if (image.run("patchelf", "--print-interpreter", dest).strip() != "/lib/nixith/" + loader
            or image.run("patchelf", "--print-rpath", dest).strip() != "/lib/nixith"
            or not set(image.run("patchelf", "--print-needed", dest).splitlines()) <= allowed):
        raise ValueError("incompatible guest client runtime")


def stage(work, base, client, target, tools, *, boot=None):
    native = target == arm.TARGET
    info = arm.validate(base, user=True, saved=True) if native else x86.validate(base)
    if info.get("console_uid") != 1000 or info["kernel"] != "7.4.0" or info["system"] != {
            "init": "ninit", "desktop": "console", "hostname": "nixith-user"}:
        raise ValueError("expected a Linux 7.4.0 user image")
    old = {name: None for name in (b"init", b"bin/console", b"bin/interactive", b"bin/user-session")}
    vm_diff.contents(base, info, collect=old)
    if boot is None:
        boot = image.source / "boot"
    if old[b"init"] != (boot / "init").read_bytes() + (boot / "start").read_bytes() or not all(old.values()):
        raise ValueError("unexpected user startup scripts")
    output, layer = work / "output", work / "layer"
    output.mkdir(mode=0o700)
    (layer / "bin").mkdir(parents=True)
    lib = layer / "lib/nixith"
    lib.mkdir(parents=True)
    if native:
        kernel = arm64.export_kernel(tools / "kernel-export")
        arm.kernel_check(kernel)
        shutil.copyfile(kernel, output / "Image")
        (lib / "export-drivers").touch()
    else:
        kernel = base / "bzImage"
        image.drivers(layer, "7.4.0", user=True, exporting=True)
    program(client, layer, native)
    # Share the driver probe, but only accept the dedicated home port.
    port = (boot / "export-init").read_bytes().replace(b"org.nixith.export", b"org.nixith.home")
    if port.count(b"org.nixith.home") != 1:
        raise ValueError("unexpected virtio startup script")
    init = (boot / "init").read_bytes() + port + b"busybox chmod 0600 /dev/vport0p1\n"
    (layer / "init").write_bytes(init + (boot / "start").read_bytes())
    (layer / "init").chmod(0o755)
    for name in ("session", "final"):
        dest = layer / "bin" / ("user-session" if name == "session" else name)
        shutil.copyfile(boot / "user-home" / name, dest)
        dest.chmod(0o755)
    hint = b"echo 'Home snapshots: home status, home save, home cancel. Use off to finish.'\n"
    command = b"exec /bin/sh -i\n"
    console = old[b"bin/console"]
    if console.count(command) != 1 or old[b"bin/interactive"].count(b"Shutdown   off") != 1:
        raise ValueError("unexpected user console")
    # The interactive command line can contain secrets. Keep ash history
    # outside /home/demo so a snapshot never captures it by default.
    history = b'export HISTFILE="$XDG_RUNTIME_DIR/ash.history"\n'
    (layer / "bin/console").write_bytes(console.replace(command, history + hint + command))
    (layer / "bin/console").chmod(0o755)
    current = (boot / "user/interactive").read_bytes()
    guide = image.user_interactive(old[b"bin/interactive"], current).replace(
        b"Shutdown   off   (all changes disappear when you leave)",
        b"Home       home status   home save   home cancel\nShutdown   off   (saves only a queued snapshot)")
    (layer / "bin/interactive").write_bytes(guide)
    overlay = output / "home.cpio"
    image.cpio(layer, overlay)
    metadata = dict(format="nixith-home-layer-1", target=target, kernel=image.sha(kernel),
                    base=info["sha256"]["initrd"] if native else info["initrd"], layer=image.sha(overlay))
    (output / "manifest.json").write_text(json.dumps(metadata, sort_keys=True, indent=2) + "\n")
    for item in output.iterdir():
        item.chmod(0o400)
    return output


def build(args):
    if os.path.lexists(args.output):
        raise ValueError(f"choose a new home layer directory: {args.output}")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        result = stage(Path(tmp), args.base, args.client, args.system, args.tools)
        image.publish(result, args.output)
    print(f"Prepared {args.system} home layer in {args.output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--system", choices=(X86, arm.TARGET), required=True)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--tools", type=Path, default=image.source / "build/arm-toolchain")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o022)
    try:
        build(args)
    except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(f"make-home: {error}")
