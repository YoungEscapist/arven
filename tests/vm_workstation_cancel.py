#!/usr/bin/env python3
"""Exercise the actual credential and cancellation paths before GPT creation."""
from contextlib import ExitStack
import secrets
import installer_guest

from vm_console_install import Console, entry, font, require, shutdown
from vm_console_refuse import wait_prompt
from vm_diagnostic import qmp_process, vm
import console_iso as iso
import console_runtime as console
import workstation
import workstation_saved


def tui_cancel(c, disk, details, password, phrase):
    c.line("vda")
    c.wait("Login password")
    c.line(password)
    c.wait("Ready")
    c.line(password)
    c.wait("New disk passphrase")
    for key, error in ((phrase[:12], "Use a disk passphrase of 16"),
                       (password, "Use different credentials"),
                       (phrase, "Disk passphrases do not match")):
        c.line(key)
        if key == phrase:
            c.wait("Ready")
            c.line(phrase + "a")
        screen = c.wait(error)
        require(password not in screen and key not in screen, "unexpected tty echo")
        require(not workstation_saved.ready(disk, details["esp"]), "partial write on refusal")
    c.line(phrase)
    c.wait("Ready")
    c.line(phrase)
    c.wait("Review installation")
    c.line("install vdb")
    c.wait("Confirmation did not match")
    c.line("")
    c.wait("Cancelled. No changes made.")
    c.snapshot("cancelled")
    installer_guest.power_off_from_disks(c)


def run(work, args):
    password, phrase = secrets.token_hex(8), secrets.token_hex(9)
    with ExitStack() as stack:
        disk = console.new_disk(stack)
        medium, details = iso.read_image(args.directory, stack, iso.WORKSTATION)
        fw = {key: vm.copy_input(args.firmware / key, sha, stack) for key, sha in vm.FIRMWARE.items()}
        cmd, fds = workstation.command(fw, medium, disk, desktop=True, network=True, optical=True, tcg=args.tcg)
        require(cmd[cmd.index("-nic") + 1] == "none", "installer acquired network")
        cmd[cmd.index("-display") + 1] = "none"
        channel, port, fds = workstation.volume_channel(stack, cmd, fds)
        proc, monitor = stack.enter_context(qmp_process(work, cmd, fds))
        port.close()
        c = Console(proc, monitor, font(work, args.font), work)
        if installer_guest.default_disk(c, args):
            tui_cancel(c, disk, details, password, phrase)
        else:
            c.wait("Disk name, rescan or off", timeout=140 if args.tcg else 40)
            for key, confirm, failure in (
                    (phrase[:12], None, "Use a disk passphrase of 16"),
                    (password, None, "Use different credentials"),
                    (phrase, phrase + "a", "Disk passphrases do not match"),
                    (phrase, phrase, "Cancelled. No changes made.")):
                c.line("vda")
                wait_prompt(c, "New password:")
                c.line(password)
                wait_prompt(c, "Confirm password:")
                c.line(password)
                wait_prompt(c, "New disk passphrase:")
                c.line(key)
                if confirm is not None:
                    wait_prompt(c, "Repeat disk passphrase:")
                    c.line(confirm)
                    if confirm == key:
                        wait_prompt(c, "Type 'install vda' to write or Enter to cancel >")
                        c.line("install vdb")
                wait_prompt(c, "Disk name, rescan or off >")
                screen = c.text()
                require(failure in screen and key not in screen and password not in screen, "unexpected response")
                require(not workstation_saved.ready(disk, details["esp"]), "partial write on refusal")
            c.snapshot("cancelled")
            c.line("off")
        shutdown(c)
        require(not workstation.confirmed(channel), "aborted installer approved a save")
        require(workstation_saved.empty(disk), "cancelled installation changed media")
        print("PASS short, reused and mismatched passphrases, wrong confirmation, blank target unchanged")


if __name__ == "__main__":
    entry(__doc__, run)
