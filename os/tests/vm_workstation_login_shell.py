#!/usr/bin/env python3
"""Exercise the Nith shell preference through the wizard, export and a cold boot."""
from contextlib import ExitStack
import os

import console_text
from installer_guest import credentials, default_disk, keys, start
from vm_console_install import entry, require, shutdown
from vm_workstation import Workstation, installed_prompt
from vm_workstation_brush import expect, output
from vm_workstation_tools import NOTICE, saved


SHELL = os.environ.get("NIXITH_LOGIN_SHELL", "brush")
UTILITIES = os.environ.get("NIXITH_LOGIN_UTILITIES", "uutils")
NAMES = {"brush": "Brush", "busybox": "BusyBox ash"}


def russian_setup(c, args, password, phrase):
    require(start(c, args, english=False), "Russian Workstation installer expected")
    aliases = {}
    console_text.load_installer_font(aliases=aliases)
    glyphs = str.maketrans(aliases)

    def visit(marker):
        return c.wait(marker.translate(glyphs))

    visit("Начать установку")
    c.snapshot("welcome-ru")
    for title in ("Язык и время", "Параметры системы", "Программы и профиль Rune", "Выберите диск"):
        keys(c, "ret" if title == "Язык и время" else "f10")
        visit(title)
    c.wait("/dev/vda")
    c.line("vda")
    visit("Пароль для входа")
    c.line(password)
    first = visit("Введено")
    c.line(password)
    visit("Фраза разблокировки диска")
    c.line(phrase)
    second = visit("Введено")
    c.line(phrase)
    screen = visit("Проверьте установку")
    require(password not in first + screen and phrase not in second + screen, "unexpected input echo")
    plan = " ".join(screen.split())
    require(("Оболочка " + NAMES[SHELL]).translate(glyphs) in plan, "Russian shell label missing")
    require("install vda" in plan and "LUKS2 + ext4" in plan, "wrong target or layout")
    c.snapshot("review-ru")
    c.line("install vda")
    c.wait("Установка завершена".translate(glyphs), timeout=350 if args.tcg else 110)
    shutdown(c)
    print("PASS Russian defaults, separate shell, console and encryption shown before writing", flush=True)


def setup(c, args, password, phrase):
    require(default_disk(c, args), "expected the Workstation wizard")
    c.wait("/dev/vda")
    c.line("vda")
    plan = " ".join(credentials(c, password, phrase).split())
    require("Shell " + NAMES[SHELL] in plan, "login shell missing on review")
    tools = "uutils" if UTILITIES == "uutils" else "BusyBox"
    require("DHCPv4 / " + tools in plan, "wrong command set on review")
    c.snapshot("review")
    c.line("install vda")
    c.wait("Installation complete", timeout=350 if args.tcg else 110)
    shutdown(c)
    print(f"PASS reviewed {SHELL} and {UTILITIES} separately before installation", flush=True)


def check_session(c):
    path = "/bin/brush" if SHELL == "brush" else "/bin/sh"
    expect(c, "echo $SHELL", path)
    expect(c, "busybox readlink /proc/$$/exe", path if SHELL == "brush" else "/bin/busybox")
    expect(c, "busybox awk -F: '$3==1000{print $7}' /etc/passwd", path)
    expect(c, "busybox readlink /bin/sh", "busybox")
    expect(c, "command -v cat", "/libexec/uutils/cat" if UTILITIES == "uutils" else "/bin/cat")
    expect(c, "echo 'echo $SHELL' | nixith system shell mine/next.nith", path)
    expect(c, "nixith system plan --installed mine/next.nith",
           "No changes to the installed configuration.\n" + NOTICE)
    require("generation 1 verified" in output(c, "nit verify"), "wrong package profile")


def run(work, args):
    require(SHELL in NAMES and UTILITIES in ("uutils", "busybox"), "unknown shell or utilities")
    with ExitStack() as stack:
        wizard = russian_setup if os.environ.get("NIXITH_LOGIN_RU") == "1" else setup
        if os.environ.get("ARVEN_MANUAL") == "1":
            import manual_guest
            wizard = manual_guest.install
        machine = Workstation(work, args, stack, setup=wizard)
        with machine.guest(graphical_login=True) as c:
            installed_prompt(c, args, first=True)
            expect(c, "arven system source", "/etc/arven/system.rune")
            expect(c, "arven --version", "Arven Linux 0.1.0-alpha.1")
            expect(c, "arv --version", "arv 0.1.0-alpha.1")
            expect(c, "rune --version", "rune 0.1.0-alpha.1")
            expect(c, "rune check /etc/arven/system.rune >/dev/null && echo ok", "ok")
            expect(c, "cat /proc/1/comm", "ninit")
            expect(c, "uname -r", "7.4.0")
            expect(c, "grep '^ID=' /etc/os-release", "ID=arven")
            require("generation 1 verified" in output(c, "arv verify"), "wrong initial profile")
            c.line("clear")
            health = output(c, "arven system doctor")
            require(health.count("[ok]") == 10 and "[!!]" not in health, "system doctor failed")
            c.snapshot("doctor")
            expect(c, "arven system save --installed example",
                   "Saved ~/example/system.rune\nReview with arven system plan ~/example/system.rune")
            expect(c, "arven system plan --installed example/system.rune",
                   "No changes to the installed configuration.\n" + NOTICE)
            expect(c, "rune check example/system.rune >/dev/null && echo valid", "valid")
            expect(c, "nixith system save --installed mine", saved("mine"))
            expect(c, "busybox cmp example/system.rune mine/next.nith && echo same", "same")
            expect(c, "p=mine/next.nith")
            expect(c, "grep 'shell = ' $p", "        shell = " + SHELL)
            expect(c, "grep 'utilities = ' $p", "        utilities = " + UTILITIES)
            check_session(c)
            c.line("clear")
            summary = " ".join(output(c, "nixith system").split())
            require(f"shell {SHELL} {SHELL}" in summary, "incorrect installed shell report")
            require(f"utilities {UTILITIES} {UTILITIES}" in summary, "incorrect utility report")
            c.snapshot("shell")
            other = "busybox" if SHELL == "brush" else "brush"
            expect(c, "q=mine/other.nith")
            expect(c, f"sed 's/shell = {SHELL}/shell = {other}/' $p >$q")
            c.line("clear")
            expect(c, "nixith system diff $p $q", f"~ shell  {SHELL} -> {other}\n" + NOTICE)
            expect(c, "nixith system plan --installed $q", f"~ shell  {SHELL} -> {other}\n" + NOTICE)
            # A utility preview never executes a shell named by the project.
            expect(c, "echo 'echo $SHELL' | nixith system shell $q", "/bin/brush" if SHELL == "brush" else "/bin/sh")
            expect(c, "echo $SHELL", "/bin/brush" if SHELL == "brush" else "/bin/sh")
            c.snapshot("diff")
            expect(c, f"sed 's/shell = {SHELL}/shell = bash/' $p >$q")
            expect(c, "nixith system plan $q 2>/dev/null || echo invalid", "invalid")
            print("PASS exported exact fields, previewed one shell change and refused unsupported shell", flush=True)
        with machine.guest(graphical_login=True) as c:
            installed_prompt(c, args, first=False)
            check_session(c)
            print("PASS cold login, unchanged shell, command set, exported project and profile", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
