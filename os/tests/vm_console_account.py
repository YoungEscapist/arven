#!/usr/bin/env python3
"""Exercise the preview layout, reboot, password replacement and safe login."""
from contextlib import ExitStack
import secrets
import time

from console_guest import Console, font
from vm_console_install import entry, command, efi, install, login, machine, require, shutdown
from vm_console_refuse import wait_prompt


def restart(c):
    # Clear all previous login prompts before testing a real in-guest reboot.
    c.line("clear")
    wait_prompt(c, "nixith>")
    c.line("reboot")
    c.wait("NixithOS shutdown complete.", timeout=30)
    c.wait("Local login   demo", timeout=90)
    wait_prompt(c, "Password:")


def menu(c, choice):
    c.line("")
    wait_prompt(c, "Choice >")
    c.line(choice)
    if choice != "off":
        wait_prompt(c, "Current password:")


def run(work, args):
    glyphs = font(work, args.font)
    first, second = secrets.token_hex(7), secrets.token_hex(7)
    with ExitStack() as stack:
        disk = efi.new_disk(stack)
        with ExitStack() as stick:
            medium, details = efi.verified(args.directory, stick, "install")
            require(not efi.ready(disk, details["esp"]), "blank disk accepted")
            with machine(work, args.firmware, medium=medium, preview_disk=disk) as (proc, mon):
                c = Console(proc, mon, glyphs, work)
                install(c, args, first)
        require(efi.ready(disk, details["esp"]), "installed disk not selected")
        with machine(work, args.firmware, preview_disk=disk) as (proc, mon):
            c = Console(proc, mon, glyphs, work)
            login(c, args, first)
            require(not command(c, "echo private >note"), "writing note")
            require("Package generation 2" in command(c, "nixith apply demo"), "applying report")
            restart(c)
            menu(c, "safe")
            c.line(second)
            screen = c.wait("Login failed.")
            require("nixith>" not in screen and second not in screen, "unexpected access")
            wait_prompt(c, "Password:")
            menu(c, "safe")
            c.line(first)
            screen = c.wait("nixith>")
            require("Temporary profile." in screen and first not in screen, "safe login")
            require(command(c, "cat note") == "private", "home missing")
            require("report" not in command(c, "nixith ps"), "saved service ran in safe mode")
            require(command(c, "cat report.log") == "42", "report ran twice")
            require("ninit-demo" in command(c, "ls /saved-profile"), "saved profile not accessible")
            c.snapshot("safe")
            print("PASS real reboot and password-protected temporary profile with preserved home", flush=True)
            restart(c)
            menu(c, "passwd")
            c.line(first)
            wait_prompt(c, "New password:")
            c.line(second)
            wait_prompt(c, "Confirm password:")
            c.line(second)
            screen = c.wait("nixith>")
            require("Password changed." in screen and first not in screen and second not in screen, "password change")
            require(command(c, "cat report.log") == "42\n42", "saved profile not resumed")
            require("Package generation 2" in command(c, "nixith status"), "lost active profile")
            restart(c)
            c.line(first)
            c.wait("Login failed.")
            wait_prompt(c, "Password:")
            login(c, args, second)
            require(command(c, "cat report.log") == "42\n42\n42", "profile not persistent")
            print("PASS password change, old password rejected, saved profile active", flush=True)
            c.line("off")
            shutdown(c)
        with machine(work, args.firmware, preview_disk=disk) as (proc, mon):
            c = Console(proc, mon, glyphs, work)
            c.wait("Local login   demo")
            for _ in range(3):
                wait_prompt(c, "Password:")
                c.line(first)
                time.sleep(0.35)
            screen = c.wait("too many attempts")
            require("nixith>" not in screen and first not in screen, "login refusal")
            shutdown(c)
            print("PASS three wrong passwords shut the guest down without a shell", flush=True)
        with machine(work, args.firmware, preview_disk=disk) as (proc, mon):
            c = Console(proc, mon, glyphs, work)
            c.wait("Password:")
            menu(c, "off")
            shutdown(c)
            print("PASS poweroff from login menu", flush=True)


if __name__ == "__main__":
    entry(__doc__, run, allow_tcg=False)
