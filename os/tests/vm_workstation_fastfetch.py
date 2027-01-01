#!/usr/bin/env python3
"""Render the shipped Fastfetch profile on both Linux consoles and in Foot."""
from contextlib import ExitStack
import time

import manual_guest
from installer_guest import keys
from vm_console_install import entry, require
from vm_workstation import Workstation, installed_prompt
from vm_workstation_brush_foot import open_foot
from vm_workstation_desktop import panel, terminal, wait_frame


def console(c, prompt, name):
    c.wait(prompt, timeout=160)
    c.line("clear")
    c.line("fastfetch")
    screen = c.wait("Kernel: Linux 7.4.0", timeout=30)
    deadline = time.monotonic() + 30
    while not screen.endswith(prompt):
        if time.monotonic() >= deadline:
            raise TimeoutError("Fastfetch did not return to Brush")
        time.sleep(0.2)
        screen = c.text()
    c.snapshot(name)
    frame = c.monitor.screen()
    for color in ("ff5555", "aa5500", "555555"):
        require(frame.pixels.count(bytes.fromhex(color)) > 1000, f"{name} missing logo color {color}")
    for marker in ("Arven Linux", "PID 1: ninit", "Memory:", "Shell: brush 0.5.0", "TERM: linux"):
        require(marker in screen, f"{name} missing {marker}")
    print(f"PASS {name} reports Arven, Linux 7.4.0 and ninit", flush=True)


def setup(c, args, password, phrase):
    console(c, manual_guest.PROMPT, "fastfetch-live")
    manual_guest.install(c, args, password, phrase)


def branded(frame):
    return (terminal(frame) and frame.pixels.count(bytes.fromhex("e62423")) > 2500
            and frame.pixels.count(bytes.fromhex("ff800c")) > 1400
            and frame.pixels.count(bytes.fromhex("535355")) > 2500)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        with machine.guest(desktop=True) as c:
            installed_prompt(c, args, first=True)
            console(c, "demo@arven arven>", "fastfetch-installed")
            c.line("desktop")
            wait_frame(c, "panel", panel, timeout=30 if args.tcg else 14)
            open_foot(c, "foot", args.tcg)
            c.line("clear")
            c.line("fastfetch")
            wait_frame(c, "fastfetch-foot", branded, timeout=35 if args.tcg else 15)
            keys(c, "f12")
            c.wait("Returned to the console.")
            c.wait("demo@arven arven>")
            print("PASS Arven logo colors in Foot and return to Brush", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
