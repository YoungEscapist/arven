#!/usr/bin/env python3
"""Render the shipped Fastfetch profile on both Linux consoles and in Foot."""
from contextlib import ExitStack
import time

from console_text import GLYPH_HEIGHT, GLYPH_WIDTH
import manual_guest
from installer_guest import keys
from vm_console_install import entry, require
from vm_workstation import Workstation, installed_prompt
from vm_workstation_brush_foot import open_foot
from vm_workstation_desktop import panel, terminal, wait_frame


def check_ribbon(frame, name):
    # Skip the command echo and the colored labels to the right of the logo.
    stride = frame.width * 3
    width = 39 * GLYPH_WIDTH * 3
    logo = b"".join(frame.pixels[y * stride:y * stride + width]
                    for y in range(GLYPH_HEIGHT, 17 * GLYPH_HEIGHT))
    for color in ("ff5555", "ff770c", "555555"):
        require(logo.count(bytes.fromhex(color)) > 1000, f"{name} missing logo color {color}")
    require(bytes.fromhex("aa5500") not in logo, f"{name} still uses stock VT brown")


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
    check_ribbon(c.monitor.screen(), name)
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
            console(c, "demo@arven arven>", "fastfetch-after-foot")
            print("PASS Arven logo colors in Foot and after returning to the console", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
