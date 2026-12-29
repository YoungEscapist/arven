"""Small synchronous QMP client for a disposable VM with a graphical console."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import tempfile
import time
import zlib


MAX_PIXELS = 4096 * 2304
MAX_LINE = 1 << 20


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    pixels: bytes

    def __post_init__(self):
        if (not 0 < self.width <= 4096 or not 0 < self.height <= 4096
                or self.width * self.height > MAX_PIXELS or len(self.pixels) != self.width * self.height * 3):
            raise ValueError("invalid RGB screen size")

    @classmethod
    def read(cls, path):
        # QEMU writes a binary P6 header. Only consume the header's final newline,
        # since the first pixel can itself contain whitespace or '#'.
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 3 * MAX_PIXELS + 256:
                raise ValueError("invalid screen dump")
            header = stream.peek(256)[:256]
            match = re.match(rb"P6\s+([0-9]{1,4})\s+([0-9]{1,4})\s+255\r?\n", header)
            if not match:
                raise ValueError("expected QEMU P6 RGB screen")
            width, height = map(int, match.groups())
            stream.read(match.end())
            return cls(width, height, stream.read(3 * MAX_PIXELS + 1))

    def diff(self, other: "Frame") -> int:
        """Count changed pixels, including areas added or removed on mode switches."""
        width, height = min(self.width, other.width), min(self.height, other.height)
        changed = self.width * self.height + other.width * other.height - 2 * width * height
        for y in range(height):
            a, b = 3 * y * self.width, 3 * y * other.width
            left, right = self.pixels[a:a + width * 3], other.pixels[b:b + width * 3]
            if left != right:
                changed += sum(x != y for x, y in zip(struct.iter_unpack("3s", left),
                                                      struct.iter_unpack("3s", right)))
        return changed

    def save(self, path: Path):
        """Write a non-interlaced RGB8 PNG with unfiltered rows."""
        def chunk(name, data):
            return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

        stride = 3 * self.width
        rows = (b"\0" + self.pixels[i:i + stride] for i in range(0, len(self.pixels), stride))
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                               + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


class Monitor:
    """The caller owns the connected socket and private working directory."""

    def __init__(self, sock: socket.socket, work: Path):
        self.sock, self.work = sock, Path(work).resolve(strict=True)
        self.buffer = bytearray()
        self.id = 0
        greeting = self._reply(time.monotonic() + 10)
        if not isinstance(greeting.get("QMP"), dict):
            raise ValueError("missing QMP greeting")
        self._execute("qmp_capabilities")

    def _reply(self, deadline):
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("no response from QMP")
            end = self.buffer.find(b"\n")
            if end > MAX_LINE or end < 0 and len(self.buffer) > MAX_LINE:
                raise ValueError("oversized QMP reply")
            if end < 0:
                old = self.sock.gettimeout()
                try:
                    self.sock.settimeout(max(0.001, deadline - time.monotonic()))
                    data = self.sock.recv(65536)
                finally:
                    self.sock.settimeout(old)
                if not data:
                    raise EOFError("QMP closed before replying")
                self.buffer.extend(data)
                continue
            line = self.buffer[:end]
            del self.buffer[:end + 1]
            if not line.strip():
                continue
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError("invalid QMP message")
            if "event" not in message:
                return message

    def _execute(self, command, **arguments):
        self.id += 1
        request = dict(execute=command, arguments=arguments, id=self.id)
        deadline = time.monotonic() + 10
        old = self.sock.gettimeout()
        try:
            self.sock.settimeout(10)
            self.sock.sendall(json.dumps(request).encode() + b"\r\n")
        finally:
            self.sock.settimeout(old)
        message = self._reply(deadline)
        if message.get("id") != self.id or "error" in message or "return" not in message:
            raise RuntimeError(f"QMP {command} failed: {str(message)[:512]}")

    def key(self, name: str, *, shift: bool = False):
        if not re.fullmatch(r"[a-z0-9_]{1,32}", name):
            raise ValueError("expected one QKeyCode")
        keys = [dict(type="qcode", data="shift")] if shift else []
        keys.append(dict(type="qcode", data=name))
        self._execute("send-key", keys=keys, **{"hold-time": 30})
        time.sleep(0.075)  # Allow the USB keyboard to release before a repeated key.

    def type_line(self, text: str):
        if not re.fullmatch(r"[a-z0-9 .-]{0,80}", text):
            raise ValueError("expected a short lowercase diagnostic command")
        for char in text:
            self.key({" ": "spc", ".": "dot", "-": "minus"}.get(char, char))
        self.key("ret")

    def screen(self) -> Frame:
        with tempfile.TemporaryDirectory(dir=self.work) as tmp:
            path = Path(tmp) / "screen.ppm"
            self._execute("screendump", filename=str(path), format="ppm")
            return Frame.read(path)
