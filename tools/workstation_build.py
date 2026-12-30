"""Assemble the optional Linux 7.4 workstation without modifying the console alpha."""
from pathlib import Path
import shutil
import subprocess as sp

import console_efi
import image
import online_curl
import online_drivers

ROOT = Path(__file__).resolve().parents[1]


def add(root, args, guide):
    drivers = online_drivers.stage(root, image.modules)
    print("Network modules:", ", ".join(drivers))
    for name in ("net-drivers", "net-dhcp"):
        console_efi.script(root, ROOT / "boot/workstation" / name, "bin/" + name)
    image.trusted_program(root, args.net, "bin/net", runtime="installed")
    (root / "etc/nixith/workstation").write_text("7.4.0\n")
    (root / "etc/os-release").write_text(
        'NAME="NixithOS Next"\nPRETTY_NAME="NixithOS Next (workstation)"\nID=nixith\nVERSION_ID=0\n')
    (root / "etc/resolv.conf").write_text("")
    (root / "etc/nsswitch.conf").write_text("hosts: files dns\n")
    for cmd in ("nslookup", "netstat"):
        (root / ("bin/" + cmd)).symlink_to("busybox")
    online_curl.stage(root)
    login = root / "bin/console"
    login.write_text(login.read_text().replace(
        "echo 'Help       commands", "echo 'Network    net status   net down   net up   nslookup   curl'\n"
        "echo 'Help       commands"))
    return guide.replace(b"Recovery   ", b"Network    net status   net wait   net up   net down   net renew   curl   nslookup\nRecovery   ")


def compress(work, root, init):
    """Stream a single initramfs with a bounded zstd window for Linux's early decoder."""
    archive = work / "layer.cpio"
    image.cpio(root, archive)
    output = work / "initrd.zst"
    with output.open("xb") as target, sp.Popen(
            ["zstd", "-q", "--single-thread", "-10", "-c"], stdin=sp.PIPE, stdout=target) as process:
        with process.stdin as stream:
            for path in (init, archive):
                with path.open("rb") as src:
                    shutil.copyfileobj(src, stream, 1 << 20)
        if process.wait():
            raise ValueError("could not compress the workstation")
    return output
