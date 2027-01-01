#!/usr/bin/env python3
"""Install System on SATA or NVMe next to a writable disk, then change controllers."""
from contextlib import ExitStack
import os
import secrets

import installer_guest
from vm_console_install import DRIVES, MODELS, blank, command, entry, require, shutdown
from vm_console_refuse import devices, digest
from vm_workstation import Workstation, console, installed_prompt

OTHER = {"sata": "nvme", "nvme": "sata"}


def setup(c, args, password, phrase):
    if os.environ.get("ARVEN_MANUAL") == "1":
        import manual_guest
        return manual_guest.install(c, args, password, phrase, target=DRIVES[args.bus], failures=True)
    require(installer_guest.default_disk(c, args), "expected the Workstation TUI")
    name = DRIVES[args.bus]
    rows = installer_guest.drives(c)
    require(len(rows) == 2 and set(rows) == {
        (name, "512", "NX-preview"), ("vda", "512", "NX-spare")
    }, "wrong list of disks, sizes or serial numbers")
    c.snapshot("select")
    if os.environ.get("NIXITH_SYSTEM_R20") == "1":
        # Entering and leaving F3 must not retain an incomplete target,
        # open a disk for inspection, or redirect the highlighted row.
        selected = rows[-1][2]
        c.type_text("vd")
        c.wait("> vd")
        installer_guest.keys(c, "f3")
        screen = c.wait("Contents not checked")
        interface = "NVMe" if args.bus == "nvme" else "SATA / SCSI"
        for disk, bus in ((name, interface), ("vda", "VirtIO")):
            expected = f"/dev/{disk} {bus} 512 MiB Candidate"
            require(expected in " ".join(screen.split()), f"missing {expected}")
        c.snapshot("overview-" + args.bus)
        installer_guest.keys(c, "end f5")
        c.wait("Scan 2")
        installer_guest.keys(c, "ret")
        screen = c.wait("Choose a disk")
        require("> vd" not in screen and selected in screen, "stale input or changed selection")
        print("PASS drive overview returned without a target, preserved selection", flush=True)
    c.line("vda")
    c.wait("Non-empty disk. No changes made.")
    c.snapshot("refuse-nonempty")
    if os.environ.get("NIXITH_SYSTEM_R20") == "1":
        installer_guest.keys(c, "f3")
        c.wait("Storage overview")
        installer_guest.keys(c, "esc")
        c.wait("Non-empty disk. No changes made.")
        print("PASS retained the rejection on return from F3", flush=True)
    c.line(name)
    plan = installer_guest.credentials(c, password, phrase, name=name)
    require("NX-preview" in plan and "NX-spare" not in plan, "review showed the wrong serial")
    c.line("install vda")
    c.wait("Confirmation did not match")
    c.snapshot("refuse-other")
    c.line("install " + name)
    screen = c.wait("Installation complete", timeout=330 if args.tcg else 100)
    require("5 / 5" in screen and "First boot" in screen, "incomplete installation")
    c.snapshot("installed")
    shutdown(c)
    print(f"PASS rejected nonempty vda and mismatched confirmation, installed on {name}", flush=True)


class TwoDisks(Workstation):
    def __init__(self, work, args, stack):
        self.bus = args.bus
        self.spare = blank(stack, console.TARGET)
        tag = secrets.token_bytes(128)
        for offset in (0, (200 << 20) + 517, console.TARGET - len(tag)):
            require(os.pwrite(self.spare, tag, offset) == len(tag), "cannot mark spare disk")
        self.before = digest(self.spare)
        super().__init__(work, args, stack, refuse=True, setup=setup)

    def prepare_drives(self, cmd, fds):
        # The normal launcher has already validated the memfd and its seals.
        # Keep the same target descriptor, changing only the controller.
        model = cmd.index("virtio-blk-pci,drive=target,bootindex=2,serial=NX-preview")
        cmd[model] = MODELS[self.bus] + ",drive=target,bootindex=2,serial=NX-preview"
        extra, pins = devices({"spare": self.spare})
        drive = model - 3
        require(cmd[drive] == "-drive" and cmd[drive + 1].startswith("if=none,id=target,"),
                "unexpected target attachment")
        cmd[drive:drive] = extra
        return (*fds, *pins)

    def verify(self):
        super().verify()
        require(digest(self.spare) == self.before, "non-target disk changed")
        print("PASS verified EFI and LUKS2, entire writable spare unchanged", flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = TwoDisks(work, args, stack)
        note = secrets.token_hex(12)
        for first, bus in ((True, args.bus), (False, OTHER[args.bus])):
            machine.bus = bus
            with machine.guest(graphical_login=True) as c:
                installed_prompt(c, args, first)

                def read(cmd):
                    return command(c, cmd).removesuffix("demo@arven").rstrip()

                require(read("uname -r") == "7.4.0" and read("id -u") == "1000", "wrong kernel or UID")
                require(read('echo "$SHELL"') == "/bin/brush", "unexpected login shell")
                part = DRIVES[bus] + ("p2" if bus == "nvme" else "2")
                require(read("ls /sys/block/dm-0/slaves") == part, "state mapped from wrong partition")
                current = read("cat /sys/block/dm-0/dm/uuid")
                require(current.startswith("CRYPT-LUKS2-") and current.endswith("-nx-state"), "wrong mapping")
                if first:
                    identity = current
                    require(not read(f"echo {note} >controller-note"), "write failed")
                else:
                    require(current == identity, "LUKS2 identity changed across controllers")
                    require(read("cat controller-note") == note, "missing note after controller change")
                require("generation 1 verified" in read("nit verify"), "package verification failed")
                print(f"PASS cold login with Brush on {part}, LUKS2 and packages verified", flush=True)


if __name__ == "__main__":
    entry(__doc__, run, storage_buses=tuple(OTHER))
