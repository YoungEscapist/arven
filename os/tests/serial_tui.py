"""Read the serial installer's alternate screen, including incremental redraws."""
import os
import re
import time

OPEN = b"\x1b[?1049h"
CLOSE = b"\x1b[?1049l"
END = b"\x1b[0m\x1b[H"
CONTROL = re.compile(rb"\x1b\[([0-9;?]*)([A-Za-z])")


class Screen:
    def __init__(self, data, size):
        self.data = data
        self.height, self.width = size
        self.rows = []
        self.text = ""
        self.offset = data.index(OPEN) + len(OPEN)

    def refresh(self):
        end = self.data.find(END, self.offset)
        if end < 0:
            return False
        end += len(END)
        self.paint(self.data[self.offset:end])
        self.offset = end
        return True

    def paint(self, frame):
        row = col = 0
        pos = 0
        for match in CONTROL.finditer(frame):
            text = frame[pos:match.start()].decode()
            if not (0 <= row < self.height and 0 <= col <= self.width - len(text)):
                raise AssertionError("installer drew outside the terminal")
            if text:
                if not self.rows or not text.isprintable():
                    raise AssertionError("unexpected installer text")
                self.rows[row][col:col + len(text)] = text
                col += len(text)
            params, cmd = match.groups()
            if cmd == b"J" and params == b"2":
                self.rows = [[" "] * self.width for _ in range(self.height)]
            elif cmd == b"H":
                row, col = (int(value) - 1 for value in (params or b"1;1").split(b";"))
            elif cmd != b"m" and (params, cmd) != (b"?25", b"l"):
                raise AssertionError("unexpected installer terminal control")
            pos = match.end()
        if pos != len(frame) or not self.rows:
            raise AssertionError("incomplete installer frame")
        self.text = "\n".join("".join(row).rstrip() for row in self.rows)


def install(console):
    screen = Screen(console.output, console.size)

    def expect(marker, keys=b"", timeout=30):
        if keys and os.write(console.master, keys) != len(keys):
            raise AssertionError("short installer input")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if screen.refresh():
                if marker in screen.text:
                    return
            elif not console.read(0.1) and console.exited() is not None:
                raise AssertionError(f"launcher exited while waiting for {marker}")
        raise AssertionError(f"timed out waiting for {marker}")

    next_page = b"\x1b[21~"
    expect("Начать установку")
    expect("Start installation", b"\t")
    expect("Language and time", b"\r")
    expect("System preferences", next_page)
    expect("Software and Nith profile", next_page)
    expect("Choose a disk", next_page)
    if not re.search(r"/dev/vda +VirtIO +512 MiB", screen.text):
        raise AssertionError("installer did not see the virtio disk")
    expect("Login password", b"\r", timeout=90)
    expect("Ready", console.password + b"\r")
    if not re.search(r"Confirm password +_$", screen.text, re.MULTILINE):
        raise AssertionError("missing password confirmation field")
    expect("Review installation", console.password + b"\r")
    if "install vda" not in screen.text or "demo@nixith" not in screen.text:
        raise AssertionError("incorrect installation review")
    expect("Installation complete", b"install vda\r", timeout=120)
    if "5 / 5" not in screen.text:
        raise AssertionError("incomplete installation progress")
    deadline = time.monotonic() + 30
    while CLOSE not in console.output[screen.offset:]:
        if time.monotonic() >= deadline or (not console.read(0.1) and console.exited() is not None):
            raise AssertionError("installer did not leave the alternate screen")
