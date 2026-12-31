"""Review a known Source Lab project in an interactive Linux terminal."""
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import os
from select import select as ready
import signal
import sys
import termios
import time
import tty


@dataclass(frozen=True)
class Project:
    labels: tuple[str, str]
    packages: str
    parameter: str
    effects: tuple[str, str]
    outputs: tuple[str, ...]


PROJECTS = {
    ("variant", "off"): Project(
        ("Hexadecimal", "Шестнадцатеричная строка"), "xxd-render", "c_array = false",
        ("show → hexadecimal string", "show → шестнадцатеричная строка"),
        ("xxd-render.nar",)),
    ("variant", "on"): Project(
        ("C array", "Массив C"), "xxd-include + xxd-render", "c_array = true",
        ("show → C array", "show → массив C"),
        ("xxd-include.nar", "xxd-render-c.nar")),
    ("component", "off"): Project(
        ("Include", "Утилита xxd"), "xxd-include", "header = false",
        ("Adds xxd --include", "Добавляет xxd --include"),
        ("xxd-include.nar",)),
    ("component", "on"): Project(
        ("Header", "Заголовок C"), "xxd-include + xxd-header", "header = true",
        ("Adds xxd-header and render-header", "Добавляет xxd-header и render-header"),
        ("xxd-include.nar", "xxd-header.nar")),
}
SYSTEMS = ("x86_64-linux", "aarch64-linux")
MIN_WIDTH, MIN_HEIGHT = 34, 10
KEY_WAIT = 0.045
POLL_INTERVAL = 0.10
PASTE_END = b"\x1b[201~"
KEYS = {ord(key): key for key in "1234jkqL"}
KEYS.update({ord("l"): "L", 10: "enter", 13: "enter"})


def language():
    locale = next((os.environ[key] for key in ("LC_ALL", "LC_MESSAGES", "LANG")
                   if os.environ.get(key)), "")
    tag = locale.lower().replace("-", "_").split(".", 1)[0].split("@", 1)[0]
    return int(tag.split("_", 1)[0] == "ru")


def check_choices(platform, choices):
    if platform not in SYSTEMS or tuple(row[:2] for row in choices) != tuple(PROJECTS):
        raise ValueError("unexpected Source Lab project list")
    for example, choice, count, steps in choices:
        expected = PROJECTS[example, choice].outputs
        if (len(steps) != len(expected) or {name for name, _ in steps} != set(expected)
                or any(type(reused) is not bool for _, reused in steps)
                or type(count) is not int or count != 2 * sum(not reused for _, reused in steps)):
            raise ValueError("unexpected Source Lab build plan")


class Keys:
    """Consume terminal escape sequences and complete bracketed pastes."""
    def __init__(self):
        self.mode = ""
        self.params = b""
        self.remaining = 0

    def expire(self):
        if self.mode == "esc":
            self.mode = ""
            return "esc"
        return None

    def feed(self, data):
        keys = []
        for byte in data:
            # A truncated terminal sequence must not trap the user in raw mode.
            if byte in (3, 4):
                keys.append("q")
                continue
            if self.mode == "paste":
                self.params = (self.params + bytes((byte,)))[-len(PASTE_END):]
                if self.params.endswith((PASTE_END, b"\x9b201~")):
                    self.mode = ""
                continue
            if self.mode in ("string", "string-escape"):
                if byte in (7, 0x9C) or (self.mode == "string-escape" and byte == 92):
                    self.mode = ""
                else:
                    self.mode = "string-escape" if byte == 27 else "string"
                continue
            if self.mode in ("csi", "ss3", "intermediate"):
                if byte == 27:
                    self.mode = "esc"
                elif 0x40 <= byte <= 0x7e or (self.mode == "intermediate" and 0x30 <= byte <= 0x3f):
                    if self.mode != "intermediate" and not self.params and byte in b"AB":
                        keys.append("k" if byte == 65 else "j")
                    paste = self.mode == "csi" and self.params == b"200" and byte == 126
                    self.mode, self.params = ("paste" if paste else ""), b""
                elif len(self.params) < 8:
                    self.params += bytes((byte,))
                continue
            if self.mode == "esc":
                self.mode = {91: "csi", 79: "ss3", 27: "esc"}.get(byte, "")
                if byte in b"]P^_X":
                    self.mode = "string"
                elif 0x20 <= byte <= 0x2f:
                    self.mode = "intermediate"
                self.params = b""
                continue
            if self.remaining:
                self.remaining -= 1
                if 0x80 <= byte <= 0xbf:
                    continue
                self.remaining = 0
            if byte == 27:
                self.mode = "esc"
            elif byte in (0x8F, 0x9B):
                self.mode, self.params = ("ss3" if byte == 0x8F else "csi"), b""
            elif byte in (0x90, 0x98, 0x9D, 0x9E, 0x9F):
                self.mode = "string"
            elif 0xC2 <= byte <= 0xF4:
                self.remaining = 1 if byte < 0xE0 else 2 if byte < 0xF0 else 3
            elif byte in KEYS:
                keys.append(KEYS[byte])
        return keys


@dataclass
class Menu:
    selected: int = 0
    confirm: bool = False
    lang: int = 0

    def key(self, key, *, save=False, visible=True):
        if key == "q":
            return "cancel"
        if key == "esc":
            if not self.confirm:
                return "cancel"
            self.confirm = False
        elif key == "L":
            self.lang = 1 - self.lang
        elif key == "enter" and visible:
            if not self.confirm:
                self.confirm = True
            elif save:
                return "save"
        elif not self.confirm:
            if key in ("1", "2", "3", "4"):
                self.selected = int(key) - 1
            elif key in ("j", "k"):
                self.selected = (self.selected + (1 if key == "j" else -1)) % len(PROJECTS)
        return None


def render(platform, choices, menu, size, color=False):
    """Render a bounded frame from the fixed project labels and verified plan."""
    cols, rows = size
    full = cols >= 67 and rows >= 18
    indent = "  " if full else ""
    width = max(0, min(cols - len(indent) - 1, 76))

    def local(en, ru):
        return (en, ru)[menu.lang]

    def line(label="", style=""):
        label = label[:width]
        return indent + (f"\x1b[{style}m{label}\x1b[0m" if color and label and style else label)

    brand = line("NixithOS Next · Source Lab r8", "1;36")
    if cols < MIN_WIDTH or rows < MIN_HEIGHT:
        warning = local("Resize to at least 34 × 10", "Расширьте окно до 34 × 10")
        return "\r\n".join((brand, line(warning), line("Esc / q"))[:rows])

    heading = local("Save project?", "Сохранить проект?") if menu.confirm else local("Choose a project", "Выбор проекта")
    if full:
        lines = [brand, line(heading.ljust(width - len(platform)) + platform, "1"),
                 line("─" * width, "2"), line(local("     Project", "     Проект").ljust(width - 13)
                                             + local("Build VMs", "Сборочные ВМ").rjust(13), "2")]
    else:
        lines = [brand, line(f"{heading} · {platform}", "1")]

    for index, (example, choice, count, _) in enumerate(choices):
        if menu.confirm and index != menu.selected:
            continue
        selected = index == menu.selected
        mark = ">" if selected else " "
        project = PROJECTS[example, choice]
        prefix = f"{mark} {index + 1}  {project.labels[menu.lang]}"
        if full:
            value = prefix.ljust(31) + project.packages
            value = value.ljust(width - 1) + str(count)
        else:
            count_label = local(f"{count} build VMs", f"{count} сбор. ВМ")
            value = prefix[:width - len(count_label) - 1].ljust(width - len(count_label)) + count_label
        lines.append(line(value, "1;36" if selected else ""))

    example, choice, _, steps = choices[menu.selected]
    project = PROJECTS[example, choice]
    effect = project.effects[menu.lang]
    build = [name for name, reused in steps if not reused]
    reuse = [name for name, reused in steps if reused]
    if full:
        lines.extend([line(), line(effect, "1"),
                      line(f"{local('Parameter', 'Параметр'):12}{project.parameter}"),
                      line(f"{local('Binary', 'Пакет'):12}hello 2.12.3 · Nixpkgs"),
                      line(f"{local('Build', 'Сборка'):12}{', '.join(build) or '—'}"),
                      line(f"{local('Reuse', 'Повторно'):12}{', '.join(reuse) or '—'}"),
                      line("─" * width, "2")])
    else:
        setup = f"{project.parameter} · {project.packages}"
        setup_lines = [setup] if len(setup) <= width else [project.parameter, project.packages]
        binary = "hello 2.12.3 · Nixpkgs"
        build_names = ", ".join(name.removesuffix(".nar") for name in build)
        reuse_names = ", ".join(name.removesuffix(".nar") for name in reuse)
        step_lines = []
        if build_names:
            step_lines.append(f"{local('Build', 'Сборка')} · {build_names}")
        if reuse_names:
            step_lines.append(f"{local('Reuse', 'Повторно')} · {reuse_names}")
        details = [*setup_lines, effect, binary, *step_lines]
        if len(lines) + len(details) + 2 <= rows:
            lines.extend(line(item) for item in details)
        else:
            lines.extend(line(item) for item in (setup, binary))
            brief = local(f"Build {len(build)} · Reuse {len(reuse)}",
                          f"Сборка {len(build)} · Повторно {len(reuse)}")
            if len(lines) + 3 <= rows:
                lines.append(line(brief))
            if len(lines) + 3 <= rows:
                lines.append(line(effect))

    if full:
        notice = local("Save the .nith project only · no VMs start",
                       "Только сохранение проекта .nith · ВМ не запускаются")
        controls = (local("Enter · save   Esc · back   q · cancel   L · RU",
                          "Enter · сохранить   Esc · назад   q · выход   L · EN") if menu.confirm else
                    local("↑↓/j/k  1–4   Enter · review   Esc/q · cancel   L · RU",
                          "↑↓/j/k  1–4   Enter · далее   Esc/q · выход   L · EN"))
    else:
        notice = local(".nith only · no VMs start", "Только .nith · без запуска ВМ")
        controls = (local("Enter save · Esc back · q · L RU", "Enter OK · Esc назад · q · L EN") if menu.confirm else
                    local("↑↓/j/k 1–4 · Enter · Esc/q · L RU", "↑↓/j/k 1–4 · Enter · Esc/q · L EN"))
    lines.extend((line(notice, "1"), line(controls, "2")))
    return "\r\n".join(lines)


def output(data):
    view = memoryview(data)
    while view:
        view = view[os.write(1, view):]


@contextmanager
def terminal():
    if not os.isatty(0) or not os.isatty(1) or not os.path.samestat(os.fstat(0), os.fstat(1)):
        raise ValueError("--choose requires one interactive terminal for input and output")
    original = termios.tcgetattr(0)
    handlers = {}

    def interrupted(signum, frame):
        raise KeyboardInterrupt

    sys.stdout.flush()
    try:
        for sig in (signal.SIGHUP, signal.SIGTERM):
            handlers[sig] = signal.signal(sig, interrupted)
        tty.setraw(0, termios.TCSAFLUSH)
        try:
            output(b"\x1b[?1049h\x1b[?25l\x1b[?2004h")
            yield
        finally:
            try:
                output(b"\x1b[?2004l\x1b[?25h\x1b[?1049l")
            except OSError as error:
                if error.errno not in (errno.EIO, errno.ENOTTY):
                    raise
    finally:
        try:
            termios.tcsetattr(0, termios.TCSAFLUSH, original)
        except termios.error as error:
            if error.args[0] not in (errno.EIO, errno.ENOTTY):
                raise
        finally:
            for sig, previous in handlers.items():
                signal.signal(sig, previous)


def select(platform, choices):
    """Return one of the known (example, choice) pairs, or None on cancellation."""
    check_choices(platform, choices)
    color = "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb"
    menu, decoder = Menu(lang=language()), Keys()
    last_frame = ""
    confirming_at, escape_at = 0, 0
    try:
        with terminal():
            while True:
                now = time.monotonic()
                cols, rows = os.get_terminal_size(0)
                size = cols or 80, rows or 24
                # Show confirmation after the first input burst has gone quiet.
                # A subsequent Enter has to arrive after this frame is drawn.
                if not confirming_at:
                    frame = render(platform, choices, menu, size, color)
                    if frame != last_frame:
                        redraw = frame.replace("\r\n", "\x1b[K\r\n")
                        output(("\x1b[H" + redraw + "\x1b[J").encode("utf-8"))
                        last_frame = frame
                deadlines = (due - now for due in (confirming_at, escape_at) if due)
                timeout = max(0, min(deadlines, default=POLL_INTERVAL))
                if ready([0], [], [], timeout)[0]:
                    data = os.read(0, 4096)
                    if not data:
                        return None
                    clean = not decoder.mode and not decoder.remaining
                    keys = decoder.feed(data)
                    now = time.monotonic()
                    escape_at = now + KEY_WAIT if decoder.mode == "esc" else 0
                    save = clean and data in (b"\r", b"\n") and confirming_at == 0
                    if confirming_at:
                        confirming_at = now + KEY_WAIT
                else:
                    now = time.monotonic()
                    if confirming_at and now >= confirming_at:
                        confirming_at = 0
                    keys = []
                    if escape_at and now >= escape_at:
                        keys = [decoder.expire()]
                        escape_at = 0
                    save = False
                visible = size[0] >= MIN_WIDTH and size[1] >= MIN_HEIGHT
                for key in keys:
                    previous = menu.confirm
                    result = menu.key(key, save=save, visible=visible)
                    if result == "cancel":
                        return None
                    if result == "save":
                        return choices[menu.selected][:2]
                    if menu.confirm != previous:
                        confirming_at = now + KEY_WAIT if menu.confirm else 0
    except KeyboardInterrupt:
        return None
