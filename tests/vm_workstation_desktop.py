#!/usr/bin/env python3
"""Exercise the installed IWC display, USB input, graphical shell and cold boot."""
from contextlib import ExitStack
import time

from vm_console_install import command, entry, require
from vm_workstation import Workstation


def wait_frame(c, name, check, timeout=14):
    deadline = time.monotonic() + timeout
    while True:
        frame = c.monitor.screen()
        if check(frame):
            frame.save(c.work / (name + ".png"))
            return
        if time.monotonic() >= deadline:
            frame.save(c.work / ("missing-" + name + ".png"))
            raise TimeoutError("missing desktop frame: " + name)
        time.sleep(0.18)


def panel(frame):
    return (frame.width == 1280 and frame.height == 720 and
            frame.pixels[:frame.width * 56 * 3].count(bytes.fromhex("1a2832")) > 2200)


def terminal(frame):
    return frame.pixels.count(bytes.fromhex("242120")) > 140000


def files(frame):
    return frame.pixels.count(bytes.fromhex("101c25")) > 90000


def click(c, x, y=28):
    # Approach the button through its hit area, like the USB tablet in GTK.
    for position in (x - 6, x - 2, x):
        point = [dict(type="abs", data=dict(axis=key, value=round(value * 32767 / size)))
                 for key, value, size in (("x", position, 1279), ("y", y, 719))]
        c.monitor._execute("input-send-event", events=point)
        time.sleep(0.10)
    for down in (True, False):
        c.monitor._execute("input-send-event", events=[dict(type="btn", data=dict(button="left", down=down))])
        time.sleep(0.12)


def chord(c, *keys):
    c.monitor._execute("send-key", keys=[dict(type="qcode", data=k) for k in keys], **{"hold-time": 65})
    time.sleep(0.25)


def run(work, args):
    with ExitStack() as stack:
        vm = Workstation(work, args, stack)
        with vm.guest(network=True, restricted=True) as c:
            require("10.0.2.15/24" in command(c, "net wait"), "missing desktop lease")
            c.line("desktop")
            wait_frame(c, "desktop", panel)
            print("PASS IWC DRM output 1280x720 and panel", flush=True)
            click(c, 224)
            wait_frame(c, "terminal", terminal)
            time.sleep(0.45)
            c.line("echo wayland >desktop-note")
            c.line("uname -r")
            c.line("net status")
            time.sleep(0.35)
            c.monitor.screen().save(work / "shell.png")
            chord(c, "meta_l", "ret")
            time.sleep(0.55)
            c.monitor.screen().save(work / "two-windows.png")
            chord(c, "meta_l", "q")
            c.line("exit")
            wait_frame(c, "close", lambda f: panel(f) and not terminal(f))
            click(c, 330)
            wait_frame(c, "files", files)
            c.monitor.key("ret")
            wait_frame(c, "edit-note", lambda f: files(f) and terminal(f))
            time.sleep(0.35)
            chord(c, "ctrl", "spc")
            for key in "ntcn":  # Russian "тест" typed on the physical US keys.
                c.monitor.key(key)
            chord(c, "ctrl", "spc")
            c.monitor.key("ret")
            chord(c, "ctrl", "s")
            time.sleep(0.4)
            c.monitor.screen().save(work / "saved-note.png")
            chord(c, "ctrl", "x")
            wait_frame(c, "back-to-files", lambda f: files(f) and not terminal(f))
            c.monitor.key("q")
            wait_frame(c, "closed-files", lambda f: panel(f) and not files(f))
            click(c, 428)
            wait_frame(c, "editor", terminal)
            time.sleep(0.35)
            chord(c, "ctrl", "x")
            wait_frame(c, "closed-editor", lambda f: panel(f) and not terminal(f))
            click(c, 1204)
            c.wait("Returned to the console.", timeout=10)
            data = "d1 82 d0 b5 d1 81 d1 82 0a 77 61 79 6c 61 6e 64 0a"
            require(" ".join(command(c, "busybox od -An -tx1 desktop-note").split()) == data,
                    "the graphical editor did not save the expected UTF-8 bytes")
            print("PASS pointer, terminal, writes, keyboard shortcuts, files, editor and return to tty1", flush=True)
            c.line("desktop")
            wait_frame(c, "second-session", panel)
            c.monitor.key("f12")
            time.sleep(0.65)
            require(command(c, "cat /proc/1/comm") == "ninit", "did not return to console")
            c.snapshot("console")
        with vm.guest(desktop=True) as c:
            wait_frame(c, "auto-offline", panel)
            c.monitor.key("f12")
            c.wait("Returned to the console.")
            c.wait("nixith>")
            require(" ".join(command(c, "busybox od -An -tx1 desktop-note").split()) == data,
                    "desktop file did not persist")
            require("generation 1 verified" in command(c, "nit verify"), "package check after desktop")
            print("PASS repeated desktop, F12, cold offline boot, saved home and nit verify", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
