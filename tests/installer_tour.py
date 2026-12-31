#!/usr/bin/env python3
"""Exercise the local installer tour on a private PTY, using only the standard library."""
import argparse
import os
from pathlib import Path
import pty
import re
import select
import subprocess
import termios
import time

ENTER = b"\r"
ESC = b"\x1b"
DOWN = ESC + b"[B"
F10 = ESC + b"[21~"
FRAME_END = ESC + b"[0m" + ESC + b"[H"
CSI = re.compile(r"\x1b\[([?0-9;]*)([A-Za-z])")


class Screen:
    """Apply the renderer's incremental cursor-addressed updates."""

    def __init__(self, master, width, height):
        self.master = master
        self.width = width
        self.height = height
        self.buffer = b""
        self.clear()

    def clear(self):
        self.rows = [[" "] * self.width for _ in range(self.height)]

    def paint(self, frame):
        x = y = offset = 0
        for match in CSI.finditer(frame):
            text = frame[offset:match.start()]
            assert 0 <= y < self.height and x + len(text) <= self.width
            assert text.isprintable(), repr(text)
            self.rows[y][x:x + len(text)] = text
            x += len(text)
            args, command = match.groups()
            if command == "H":
                y, x = (int(value) - 1 for value in (args or "1;1").split(";"))
            elif command == "J" and args == "2":
                self.clear()
            else:
                assert command in ("m", "h", "l"), match.group()
            offset = match.end()
        assert offset == len(frame)
        return "\n".join("".join(row).rstrip() for row in self.rows)

    def wait(self, *expected, send=b""):
        if send:
            os.write(self.master, send)
        deadline = time.monotonic() + 5
        display = ""
        while time.monotonic() < deadline:
            if FRAME_END in self.buffer:
                frame, self.buffer = self.buffer.split(FRAME_END, 1)
                display = self.paint((frame + FRAME_END).decode())
                if all(text in display for text in expected):
                    return display
            elif select.select([self.master], [], [], deadline - time.monotonic())[0]:
                self.buffer += os.read(self.master, 65536)
        raise AssertionError(f"Expected {expected!r} on screen\n{display}")


def inventory(screen):
    display = screen.wait("Обзор дисков", "Кандидаты   2 / 6", "/dev/nvme0n1", "USB",
                          "Есть разделы", "Только чтение", "Не 512 Б", send=ESC + b"[[C")
    assert "DEMO-01" not in display
    screen.wait("Storage overview", "Candidates   2 / 6", "Contents not checked",
                "Has partitions", "Not 512 B", "Read only", send=b"\t")
    screen.wait("logical sector", send=ESC + b"[F")
    screen.wait("Scan 2", "initial requirements", send=ESC + b"[15~")
    screen.wait("Обзор дисков", "Поиск 2", send=b"\t")
    screen.wait("Начать установку", send=ESC)
    screen.wait("Обзор дисков", send=ESC + b"OR")
    screen.wait("Начать установку", send=ENTER)


def complete(screen):
    screen.wait("Start installation", "Exit demo", send=b"\t")
    screen.wait("Installation guide", "Before you start", send=ESC + b"OP")
    screen.wait("Keyboard", "Arrows select rows", send=DOWN)
    screen.wait("Start installation", send=ESC)
    screen.wait("Installer language", "UTC", send=ENTER)
    screen.wait("Choose a time zone", send=DOWN + ENTER)
    screen.wait("Выберите часовой пояс", send=b"\t")
    screen.wait("Choose a time zone", send=b"\t")
    screen.wait("Europe/Moscow", "1 / 1", send=b"moscow")
    screen.wait("Installer language", "Europe/Moscow", send=ENTER)
    screen.wait("System preferences", "User name", send=F10)
    screen.wait("Local account", "Rules", send=ENTER)
    screen.wait("Учётная запись", "Правила", send=b"\t")
    screen.wait("Local account", "Rules", send=b"\t")
    screen.wait("Check the name", send=b"root" + ENTER)
    screen.wait("System preferences", "alice", send=b"\x15alice" + ENTER)
    screen.wait("Software and Nith profile", send=F10)
    screen.wait("Base includes hello", send=DOWN + ENTER)
    screen.wait("Choose a disk", "/dev/vda", "512 MiB", "/dev/nvme0n1", "16384 MiB", send=F10)
    screen.wait("Storage overview", "Candidate", "Has partitions", send=b"vd" + ESC + b"[13~")
    back = screen.wait("Choose a disk", "DEMO-01", send=ENTER)
    assert "> vd" not in back
    screen.wait("Checking disk", send=ENTER)
    screen.wait("Check cancelled", send=ESC)
    screen.wait("DEMO-02", send=DOWN)
    screen.wait("DEMO-01", send=ESC + b"[15~")
    screen.wait("Checking disk", "/dev/nvme0n1", send=b"nvme0n1" + ENTER)
    screen.wait("Login password", "Enter for sample")
    screen.wait("Пароль для входа", "Enter для примера", send=b"\t")
    screen.wait("Login password", "Enter for sample", send=b"\t")
    prompt = screen.wait("Login password", "Ready", send=b"ignored" + ENTER)
    assert "ignored" not in prompt
    screen.wait("Disk passphrase", "Enter for sample", send=ENTER)
    screen.wait("Disk passphrase", "Ready", send=ENTER)
    screen.wait("Review installation", "16254 MiB", "alice@nixith",
                "Europe/Moscow", "hello, ripgrep, jq", send=ENTER)
    screen.wait("Проверьте установку", "Предпросмотр", send=b"\t")
    screen.wait("Имитация установки", send=ENTER)
    screen.wait("Демонстрация завершена", "Без записи", "5 / 5")


def compact(screen):
    """The smallest supported layout can review every field before confirmation."""
    screen.wait("Start installation", send=b"\t")
    screen.wait("Language and time", send=ENTER)
    screen.wait("System preferences", "Continue", send=F10)
    screen.wait("Account display name", send=DOWN + DOWN + ENTER)
    screen.wait("Анна", send="Анна".encode())
    screen.wait("System preferences", "Анна", send=ENTER)
    screen.wait("All three fields are required", send=DOWN + DOWN + ESC + b"[D")
    screen.wait("Gateway", "10.0.2.33/24", send=b"10.0.2.33/24\r")
    screen.wait("10.0.2.2", send=b"10.0.2.2\r")
    screen.wait("Check the address", send=b"256.0.0.2\r")
    screen.wait("System preferences", "Static IPv4", send=b"\x1510.0.2.3\r")
    screen.wait("Software and Nith profile", send=F10)
    screen.wait("Choose a disk", send=F10)
    screen.wait("Select a listed disk", send=b"vd.a\r")
    # Include Escape already in the input queue when the initial scan frame appears.
    screen.wait("Check cancelled", send=ENTER + ESC)
    screen.wait("Login password", send=ENTER)
    for marker in ("Ready", "Disk passphrase", "Ready", "Review installation"):
        screen.wait(marker, send=ENTER)
    screen.wait("10.0.2.33/24", "Nith from ISO", send=ESC + b"[F")
    screen.wait("Confirmation did not match", send="install vdaя\r".encode())
    screen.wait("Login password", send=ESC)
    screen.wait("Choose a disk", send=ESC)
    os.write(screen.master, b"off\r")


def exercise(binary, width, height):
    master, slave = pty.openpty()
    try:
        termios.tcsetwinsize(slave, (height, width))
        original = termios.tcgetattr(slave)
        screen = Screen(master, width, height)
        child = subprocess.Popen([binary], stdin=slave, stdout=slave, stderr=slave,
                                 start_new_session=True)
        try:
            screen.wait("Начать установку", "Выйти из демо", "DEMO", "F3")
            inventory(screen)
            mode = termios.tcgetattr(slave)
            assert not mode[3] & (termios.ICANON | termios.ECHO | termios.ISIG)
            if width == 68:
                compact(screen)
            elif width == 80:
                complete(screen)
            else:
                screen.wait("Справка", "Подготовка", send=ESC + b"OP")
                screen.wait("У С Т А Н О В К А", "Workstation", send=ESC)
                screen.wait("Язык и время", send=ENTER)
                termios.tcsetwinsize(slave, (18, 60))
                screen.wait("Need 68 x 21")
                termios.tcsetwinsize(slave, (height, width))
                screen.wait("Язык и время")
                screen.wait("Параметры системы", send=F10)
                screen.wait("Программы и профиль Nith", send=F10)
                screen.wait("Выберите диск", "DEMO-01", send=F10)
                screen.wait("Пароль для входа", "Enter для примера", send=ENTER)
                screen.wait("Пароль для входа", "Введено", send=ENTER)
                screen.wait("Фраза разблокировки диска", send=ENTER)
                screen.wait("Фраза разблокировки диска", "Введено", send=ENTER)
                screen.wait("Проверьте установку", "382 MiB", "demo@nixith", send=ENTER)
                screen.wait("Пароль для входа", send=ESC)
                screen.wait("Выберите диск", send=ESC)
                screen.wait("Программы и профиль Nith", send=ESC)
                screen.wait("Параметры системы", send=ESC)
                screen.wait("Язык и время", send=ESC)
                screen.wait("Начать установку", send=ESC)
                screen.wait("►  Выйти из демо", send=b"q")
                os.write(master, ENTER)
            assert child.wait(timeout=5) == 0
            assert termios.tcgetattr(slave) == original
            while select.select([master], [], [], 0)[0]:
                screen.buffer += os.read(master, 65536)
            assert screen.buffer.endswith(b"\x1b[0m\x1b[?25h\x1b[?1049l")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    finally:
        os.close(master)
        os.close(slave)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve()
    for size in ((68, 21), (80, 24), (160, 50)):
        exercise(binary, *size)
        print(f"Installer tour {size[0]}x{size[1]} passed")


if __name__ == "__main__":
    main()
