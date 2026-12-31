#!/usr/bin/env python3
"""Verify the workstation CLI and exact network choice in a private copy without QEMU."""
import argparse
import json
from contextlib import ExitStack
from pathlib import Path
import os
import shutil
import socket
import tempfile

from console_iso_inputs import ROOT, copy_preview, iso, preview
import console_runtime as console
import workstation


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def status_protocol():
    start, done = b"NX-BOOT\n", b"NX-CLOSED\n"
    for payload, expected in ((b"", False), (start, False), (done, False), (start + done, True),
                              (start + done + start, False), ((start + done) * 2, True),
                              (start + done + b"\0", False), ((start + done) * 500, False)):
        controller, guest = socket.socketpair()
        with controller, guest:
            guest.sendall(payload)
            guest.shutdown(socket.SHUT_WR)
            require(workstation.confirmed(controller) is expected, "accepted an incomplete shutdown")


def alternate(work, media):
    chosen = work / "separate kit"
    media.rename(chosen)
    preview(work, 0, "Комплект Workstation: separate kit", "workstation", "--kit", chosen.name, "--check")
    preview(work, 2, "--kit is only", "installer", "--kit", chosen.name)
    preview(work, 2, "only once", "workstation", "--kit", chosen.name, "--kit", "other")
    preview(work, 2, "--source only", "workstation", "--source", "--kit", chosen.name)
    (work / "link").symlink_to(chosen)
    preview(work, 1, "user-owned ISO", "workstation", "--kit", "link", "--check")
    extra = chosen / "unexpected"
    extra.touch()
    preview(work, 1, "extra files", "workstation", "--kit", chosen.name, "--vm", "bad")
    extra.unlink()
    guide = chosen / "README.ru.md"
    original = guide.read_bytes()
    guide.write_bytes(original + b"bad")
    preview(work, 1, "kit checksums", "workstation", "--kit", chosen.name, "--vm", "bad")
    guide.write_bytes(original)
    metadata = chosen / "BUILD.json"
    original = metadata.read_bytes()
    metadata.write_bytes(original + b" ")
    preview(work, 1, "kit checksums", "workstation", "--kit", chosen.name, "--check")
    build = json.loads(original)
    build["workstation"]["first_profile"] = {"bytes": 40, "activation": "auto", "sha256": "0"*64}
    metadata.write_text(json.dumps(build))
    preview(work, 1, "invalid first-login profile", "workstation", "--kit", chosen.name, "--check")
    metadata.write_bytes(original)
    require(not (work / "build/workstation").exists(), "invalid kit created a VM directory")
    chosen.rename(media)


def verify(work, media, firmware):
    status_protocol()
    copy_preview(work, firmware)
    for module in ("workstation.py", "workstation_saved.py", "workstation_backup.py", "workstation_default.py"):
        shutil.copyfile(ROOT / "tools" / module, work / "tools" / module)
    alternate(work, media)
    preview(work, 0, "Workstation · Linux 7.4.0", "workstation", "--check")
    preview(work, 0, "IPv4", "workstation", "--network", "--check")
    preview(work, 0, "IWC", "workstation", "--desktop", "--check")
    preview(work, 2, "--desktop is only", "installer", "--desktop")
    preview(work, 0, "workstation.nith", "workstation", "--source")
    preview(work, 0, "next.nith", "workstation", "--edition", "system", "--source")
    preview(work, 0, "next-iwc.nith", "workstation", "--edition", "system-iwc", "--source")
    for edition, parent in (("system-tools", "next-tools-7.4"), ("system-r3", "next-r3-7.4"),
                            ("system-r4", "next-r4-7.4"), ("system-r5", "next-r5-7.4"),
                            ("system-r6", "next-r6-7.4"), ("system-r7", "next-r7-7.4"),
                            ("system-r8", "next-r8-7.4"), ("system-r9", "next-r9-7.4"),
                            ("system-r10", "next-r10-7.4"), ("system-r11", "next-r11-7.4"),
                            ("system-r12", "next-r12-7.4"), ("system-r13", "next-r13-7.4"),
                            ("system-r14", "next-r14-7.4"), ("system-r15", "next-r15-7.4"),
                            ("system-r16", "next-r16-7.4"), ("system-r17", "next-r17-7.4"),
                            ("system-r18", "next-r18-7.4"), ("system-r19", "next-r19-7.4"),
                            ("system-r20", "next-r20-7.4"), ("system-r21", "next-r21-7.4")):
        name = {"system-r4": "next-listing.nith", "system-r5": "next-shell.nith",
                "system-r6": "next-utilities.nith", "system-r7": "next-personal.nith",
                "system-r8": "next-personal.nith", "system-r9": "next-personal.nith",
                "system-r10": "next-network.nith", "system-r11": "next-network.nith",
                "system-r12": "next-network.nith", "system-r13": "next-r13.nith",
                "system-r14": "next-r13.nith", "system-r15": "next-r13.nith",
                "system-r16": "next-r13.nith", "system-r17": "next-r17.nith",
                "system-r18": "next-r17.nith", "system-r19": "next-r19.nith",
                "system-r20": "next-r19.nith", "system-r21": "next-r19.nith"}.get(edition, "next-tools.nith")
        preview(work, 0, name, "workstation", "--edition", edition, "--source")
        tools = work / "build" / parent / "kit"
        storage = work / (edition + "-media")
        storage.mkdir()
        tools.parent.symlink_to(storage, target_is_directory=True)
        media.rename(tools)
        try:
            preview(work, 0, "Workstation · Linux 7.4.0", "workstation", "--edition", edition, "--check")
            if edition in ("system-r19", "system-r20", "system-r21"):
                preview(work, 0, "next-r19.nith", "workstation", "--source")
                preview(work, 0, parent + "/kit", "workstation", "--check")
            if edition == "system-r18":
                preview(work, 0, "next-r17.nith", "workstation", "--source")
                preview(work, 0, "next-r18-7.4/kit", "workstation", "--check")
                preview(work, 0, "next-r17.nith", "workstation", "--edition", "system-r17", "--source")
        finally:
            tools.rename(media)
    preview(work, 2, "--edition is only", "installer", "--edition", "system")
    preview(work, 2, "not allowed", "workstation", "--edition", "system", "--kit", "other")
    preview(work, 2, "only once", "workstation", "--edition", "system", "--edition", "system-iwc")
    preview(work, 1, "no installed workstation VM", "workstation", "--vm", "fresh", "--check")
    for option in ("--tty", "--iso", "--live", "--uefi", "--packages"):
        preview(work, 2, "workstation accepts", "workstation", option)
    preview(work, 1, "VM name", "workstation", "--vm", "../disk", "--check")
    preview(work, 2, "only available with workstation", "installer", "--backup", "save.nx")
    preview(work, 2, "not allowed", "workstation", "--vm", "fresh", "--backup", "out.nx", "--check")
    preview(work, 2, "only once", "workstation", "--backup", "a.nx", "--backup", "b.nx")
    preview(work, 1, "use --vm", "workstation", "--backup", "out.nx")
    preview(work, 1, "use --vm", "workstation", "--vm", "fresh", "--network", "--restore-from", "a.nx")
    preview(work, 1, "no installed workstation VM", "workstation", "--vm", "fresh", "--backup", "out.nx")
    broken = work / "broken.nx"
    broken.write_bytes(b"truncated")
    broken.chmod(0o600)
    preview(work, 1, "incomplete VM", "workstation", "--vm", "fresh", "--restore-from", "broken.nx")
    require(not (work / "out.nx").exists(), "invalid transfer wrote a file")
    require(not (work / "build/workstation").exists(), "check created persistent state")
    with ExitStack() as stack:
        fw = {key: iso.vm.copy_input(firmware / key, sha, stack) for key, sha in iso.vm.FIRMWARE.items()}
        disk = console.new_disk(stack)
        disc, _ = iso.read_image(media, stack, iso.WORKSTATION)
        for cd in (disc, None):
            for network in (False, True):
                cmd, fds = workstation.command(fw, cd, disk, network=network, optical=True, desktop=True)
                require(cmd[cmd.index("-display") + 1] == "gtk,gl=off,zoom-to-fit=on", "cropped display")
                require(("type=1,product=NixithDesktop" in cmd) == (cd is None), "wrong graphical startup")
                require(("usb-tablet,bus=usb.0,port=3" in cmd) == (cd is None), "unexpected pointer")
                enabled = network and cd is None
                require(cmd.count("-netdev") == int(enabled), "unexpected network")
                if enabled:
                    require(cmd[cmd.index("-netdev") + 1] == "user,id=eth,ipv4=on,ipv6=off" and
                            "-nic" not in cmd and "virtio-net-pci,netdev=eth,romfile=" in cmd, "incorrect adapter")
                else:
                    require(cmd[cmd.index("-nic") + 1] == "none", "offline VM has a NIC")
                require(not any("hostfwd" in item or "guestfwd" in item for item in cmd), "unexpected forwarding")
                require(fds == (*fw.values(), disk, *((disc,) if cd else ())), "unexpected drive descriptors")
    print("PASS workstation CLI, alternate kits, no persistent changes, offline installation, opt-in post-install network")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o077)
    iso.verify_kit(args.directory, iso.WORKSTATION)
    with tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
        work = Path(folder)
        media = work / "build/workstation-7.4"
        shutil.copytree(args.directory, media, copy_function=shutil.copyfile)
        verify(work, media, args.firmware)
