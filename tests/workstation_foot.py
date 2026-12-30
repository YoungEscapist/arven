#!/usr/bin/env python3
"""Check that foot can load its ELF closure, config, locale and font without Nix."""
import os
from pathlib import Path
import shutil
import subprocess as sp
from tempfile import TemporaryDirectory

from tools.workstation_foot import stage


def verify(root: Path) -> None:
    stage(root)
    shutil.copyfile(os.environ["BUSYBOX"], root / "bin/busybox")
    (root / "bin/busybox").chmod(0o755)
    (root / "bin/sh").symlink_to("busybox")
    for folder in ("tmp", "run", "home/demo"):
        (root / folder).mkdir(parents=True)
    (root / "etc/passwd").write_text("demo:x:1000:1000:Demo:/home/demo:/bin/sh\n")

    guest = [
        "bwrap", "--unshare-all", "--uid", "1000", "--gid", "1000",
        "--clearenv", "--ro-bind", root, "/", "--tmpfs", "/home/demo",
        "--setenv", "HOME", "/home/demo", "--setenv", "PATH", "/bin",
        "--setenv", "XDG_RUNTIME_DIR", "/run", "--chdir", "/home/demo",
    ]
    listed = sp.check_output([
        *guest, "/lib/foot/ld-linux-x86-64.so.2", "--list", "/libexec/foot",
    ], text=True, timeout=10)
    for line in listed.splitlines():
        provider = line.strip().rsplit(" => ", 1)[-1].split()[0]
        if provider != "linux-vdso.so.1" and not provider.startswith("/lib/foot/"):
            raise AssertionError(f"unexpected foot library: {line}")

    sp.run([*guest, "/bin/foot", "--version"], check=True, timeout=10)
    sp.run([*guest, "/bin/foot", "--check-config"], check=True, timeout=10)
    # Loading the font precedes any Wayland connection attempt.
    startup = sp.run([*guest, "/bin/foot", "--log-level=info"],
                     capture_output=True, text=True, timeout=10)
    for message in (
        "locale: C.UTF-8",
        "loading configuration from /etc/xdg/foot/foot.ini",
        "/usr/share/fonts/truetype/DejaVuSansMono.ttf",
        "failed to connect to wayland",
    ):
        if message not in startup.stderr:
            raise AssertionError(f"expected {message!r} in foot startup log:\n{startup.stderr}")
    for term in ("foot", "foot-direct"):
        sp.check_output(["infocmp", "-A", root / "usr/share/terminfo", term], timeout=10)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="workstation-foot-", dir="/dev/shm") as folder:
        verify(Path(folder))
    print("PASS isolated workstation foot runtime, configuration, font and terminfo")
