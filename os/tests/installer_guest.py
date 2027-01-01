"""Drive Next setup through the visible console, including the original line UI."""
import re
import time

import console_text


def keys(c, seq):
    for key in seq.split():
        c.monitor.key(key)


def start(c, args, *, english=True):
    """Recognize the legacy VGA prompt or the new Terminus welcome screen."""
    aliases = {}
    try:
        ui = console_text.load_installer_font(aliases=aliases)
    except FileNotFoundError:
        ui = None
    # Compare glyphs, not codepoints. For example, Cyrillic О and Latin O
    # have a single physical glyph on this 256-character virtual console.
    translate = str.maketrans(aliases)
    title = "Начать установку".translate(translate)
    until = time.monotonic() + (140 if args.tcg else 45)
    while time.monotonic() < until:
        if c.proc.poll() is not None:
            raise RuntimeError("guest exited during setup")
        frame = c.monitor.screen()
        if "Disk name, rescan or off" in console_text.read(frame, c.font):
            return False
        if ui:
            screen = console_text.read(frame, ui)
            if title in screen or "Start installation" in screen:
                c.font = ui
                if english and title in screen:
                    keys(c, "tab")
                    c.wait("Start installation")
                return True
        time.sleep(0.16)
    c.snapshot("startup-error")
    raise TimeoutError("neither welcome screen nor setup prompt appeared")


def default_disk(c, args):
    if not start(c, args):
        return False
    for key, title in (("ret", "Language and time"), ("f10", "System preferences"),
                       ("f10", "Software and Rune profile"), ("f10", "Choose a disk")):
        keys(c, key)
        c.wait(title)
    return True


def drives(c):
    """Take the serial number of each highlighted row from its detail area."""
    names = re.findall(r"/dev/(\w+)\s+.*?\s+(\d+) MiB", c.text())
    rows = []
    for pos, (name, size) in enumerate(names):
        if pos:
            keys(c, "down")
        screen = c.wait(f"{pos + 1} / {len(names)}")
        serial = re.search(r"\bSN\s+(\S+)", screen)
        if not serial:
            raise AssertionError(f"serial number absent for {name}")
        rows.append((name, size, serial[1]))
    return rows


def power_off_from_disks(c):
    for title in ("Software and Rune profile", "System preferences", "Language and time",
                  "Start installation"):
        keys(c, "esc")
        c.wait(title)
    keys(c, "end ret")


def credentials(c, password, phrase=None, *, name="vda"):
    c.wait("Login password")
    c.line(password)
    first = c.wait("Ready")
    c.line(password)
    if phrase is not None:
        c.wait("New disk passphrase")
        c.line(phrase)
        first += c.wait("Ready")
        c.line(phrase)
    plan = c.wait("Review installation")
    if password in first + plan or (phrase and phrase in first + plan):
        raise AssertionError("credential echo")
    if f"install {name}" not in plan:
        raise AssertionError("unexpected confirmation target")
    expected = "LUKS2 + ext4" if phrase else "ext4 unencrypted"
    if expected not in plan:
        raise AssertionError("missing partition description")
    return plan


def install(c, args, password, phrase=None, *, name="vda"):
    c.snapshot("select")
    if f"/dev/{name}" not in c.text():
        raise AssertionError("selected drive missing")
    c.line(name)
    credentials(c, password, phrase, name=name)
    c.snapshot("confirm")
    c.line("install " + name)
    screen = c.wait("Installation complete", timeout=330 if args.tcg else 100)
    if "5 / 5" not in screen or "First boot" not in screen:
        raise AssertionError("incomplete installation")
    c.snapshot("installed")
    print(f"PASS interactive setup on {name}, final EFI verified", flush=True)
