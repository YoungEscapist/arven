#!/usr/bin/env python3
"""Exercise Russian setup, a fixed IPv4 address, illustrated review and real XKB switching."""
from contextlib import ExitStack
import os
import time

import console_text
from installer_guest import keys, start
from vm_console_install import command as console_command, entry, require, shutdown
from vm_workstation import Workstation
from vm_workstation_desktop import chord, click, panel, terminal, wait_frame


SYSTEM = os.environ.get("NIXITH_DEFAULT_CONSOLE") == "1"
SYSTEM_R17 = os.environ.get("NIXITH_SYSTEM_R17") == "1"
PRESET = SYSTEM_R17 or any(os.environ.get(key) == "1" for key in (
    "NIXITH_SYSTEM_R7", "NIXITH_SYSTEM_R8", "NIXITH_SYSTEM_R9", "NIXITH_SYSTEM_R10",
))


def command(c, text):
    result = console_command(c, text)
    return result.removesuffix("demo@nixith-next").rstrip() if SYSTEM else result


def setup(c, args, password, phrase):
    require(start(c, args, english=False), "Russian TUI image required")
    aliases = {}
    console_text.load_installer_font(aliases=aliases)
    glyphs = str.maketrans(aliases)

    def visit(steps, marker, stem=None, timeout=30):
        keys(c, steps)
        screen = c.wait(marker.translate(glyphs), timeout=timeout)
        if stem:
            c.snapshot(stem)
        return screen

    visit("", "Начать установку", "welcome")
    visit("f1", "Подготовка", "guide")
    visit("esc", "Начать установку")
    visit("ret down ret", "Поиск по городу")
    c.type_text("Moscow")
    visit("", "Europe/Moscow", "city")
    visit("ret down ret", "Поиск по коду раскладки")
    c.type_text("de")
    visit("", "Германия", "keyboard")
    visit("ret down ret", "Поиск по коду локали")
    c.type_text("ru_RU")
    visit("", "ru_RU.UTF-8", "locale")
    visit("ret", "Язык и время", "region")
    visit("f10 down down ret", "Имя в учётной записи")
    keys(c, "f2")
    c.type_text("Fyyf Djkrjdf")
    visit("", "Анна Волкова", "name")
    direction = "left" if SYSTEM else "right"
    visit(f"ret down {direction} down ret", "Получать адрес")
    visit("down down", "Задать свой адрес", "ethernet")
    visit("ret", "Все три поля обязательны")
    c.line("10.0.2.33/24")
    c.line("192.0.2.1")
    c.line("10.0.2.3")
    visit("", "Проверьте адрес", "invalid")
    keys(c, "up")
    c.line("10.0.2.2")
    visit("", "10.0.2.2", "ipv4")
    visit("ret", "Параметры системы", "system")
    visit("f10 down" if PRESET else "f10 spc down spc", "Поиск файлов", "packages")
    visit("f10", "Выберите диск", "disk")
    visit("ret", "Пароль для входа", "access")
    c.line(password)
    visit("", "Введено")
    c.line(password)
    visit("", "Фраза разблокировки диска", "encryption")
    c.line(phrase)
    visit("", "Введено")
    c.line(phrase)
    plan = visit("", "Проверьте установку", "plan")
    for item in ("Анна Волкова", "Europe/Moscow", "ru_RU.UTF-8", "US,DE", "IWC", "10.0.2.33/24 10.0.2.2 10.0.2.3",
                 "LUKS2 + ext4", "hello, ripgrep, jq, fd", "install vda"):
        require(item.translate(glyphs) in plan, f"plan is missing {item!r}")
    require(password not in plan and phrase not in plan, "credential echo")
    c.line("install vda")
    visit("", "Идёт запись", "progress")
    visit("", "Установка завершена", "complete", timeout=350 if args.tcg else 120)
    shutdown(c)
    print("PASS Russian setup, Cyrillic name, German keyboard, locale, static IPv4 and reviewed system settings")


def export_static(work, c):
    from pathlib import Path
    from vm_workstation_rebuild import ROOT, capture, workstation_system
    from vm_workstation_tools import NOTICE, exported, saved

    def get(cmd):
        return command(c, cmd)

    # These are disposable guest addresses, never addresses of a real machine.
    if SYSTEM_R17:
        profile = "next-r17.nith"
    elif os.environ.get("NIXITH_SYSTEM_R13") == "1":
        profile = "next-r13.nith"
    else:
        profile = "next-network.nith"
    project = workstation_system.compile_project(
        ROOT / "configs/console" / profile, ROOT / "build/nith-host",
        Path(os.environ.get("NIXITH_TEST_NINIT", ROOT / "build/user-bin/ninit")),
        Path(os.environ.get("NIXITH_TEST_ENGINE", ROOT / "build/access-rattle")))
    expected = project.sources.copy()
    require(set(expected) == {"next.nith", "workstation.nith", "etc/passwd", "etc/group"},
            "unexpected public inputs")
    for before, after in ((b"desktop = console", b"desktop = iwc"),
                          (b'keyboard = "us,ru"', b'keyboard = "us,de"'),
                          (b"network = dhcp", b'network = ["10.0.2.33/24", "10.0.2.2", "10.0.2.3"]')):
        require(expected["next.nith"].count(before) == 1, "unexpected original defaults")
        expected["next.nith"] = expected["next.nith"].replace(before, after)
    require(get("nixith system save --installed --include-ipv4 transfer") == saved("transfer"),
            "explicit IPv4 export failed")
    require(get("nixith system plan --installed transfer/next.nith")
            == "No changes to the installed configuration.\n" + NOTICE, "different static export")
    require(get("nixith system save --draft --include-ipv4 draft") == exported("draft", "fd,jq"),
            "static export of personal choices failed")
    require(get("t=transfer/next.nith") == "", "variable")
    require(get("busybox cmp $t draft/next.nith && echo same") == "same", "two exports differ")
    require(get("busybox sed 's/2.33\\//2.42\\//' $t >transfer/edit.nith") == "", "edit failed")
    require(get("nixith system diff $t transfer/edit.nith")
            == "~ network  static IPv4 settings changed\n" + NOTICE, "addresses in diff or no change")
    c.snapshot("private-diff")
    require(get("busybox sed 's/10.0.2.2/10.0.3.2/' $t >transfer/bad.nith") == "", "edit failed")
    bad = get("nixith system plan transfer/bad.nith || echo refused")
    require(bad.endswith("refused") and "10.0." not in bad, "invalid gateway exposed or accepted")
    received = capture(get, expected)
    workstation_system.write_project(work / "transferred", received)
    print("PASS explicitly exported IPv4 and first-login choices, verified all four files over VGA", flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        with machine.guest(network=True, restricted=True, desktop=True) as c:
            review = c.wait("Type view, apply or Enter to keep a draft", timeout=70)
            require("+ jq" in review and "+ fd" in review and "+ tree" not in review, "wrong draft")
            c.line("")
            wait_frame(c, "desktop", panel, timeout=60)
            click(c, 224)
            wait_frame(c, "terminal", terminal)
            time.sleep(0.65)
            c.line("echo $LC_ALL $XKB_DEFAULT_LAYOUT >locale")
            # With the German group active, the US Y key produces Z.
            c.type_text("echo ")
            chord(c, "ctrl", "spc")
            c.type_text("y")
            chord(c, "ctrl", "spc")
            c.line(" >key")
            c.line("net status")
            time.sleep(0.55)
            c.monitor.screen().save(work / "active.png")
            c.line("exit")
            wait_frame(c, "closed", lambda frame: panel(frame) and not terminal(frame))
            c.monitor.key("f12")
            c.wait("Returned to the console.")
            c.wait("nixith>")
            if SYSTEM:
                report = " ".join(command(c, "nixith system").split())
                for row in ("language ru ru", "locale ru_RU.UTF-8 ru_RU.UTF-8",
                            "network dhcp static", "desktop console iwc", "keyboard us,ru us,de"):
                    require(row in report, f"missing {row} in installed settings: {report!r}")
                require("10.0.2." not in report, "system overview exposed a private network address")
                c.snapshot("static-settings")
                if SYSTEM_R17 or os.environ.get("NIXITH_SYSTEM_R16") == "1":
                    c.line("clear")
                    health = command(c, "nixith system doctor; echo $?")
                    require(health.endswith("\n0") and health.count("[ok]") == 10
                            and "network=static" in health and "10.0." not in health
                            and "192.0." not in health and "ru_RU" not in health
                            and "nixith-next" not in health and "Europe/" not in health,
                            "unavailable or non-private diagnostic for installed IPv4 settings")
                    c.snapshot("static-doctor")
                    print("PASS diagnostics disclose the selected network mode only", flush=True)
                if os.environ.get("NIXITH_SYSTEM_TOOLS") == "1":
                    from vm_workstation_tools import VANILLA, saved
                    result = command(c, "nixith system save --installed address")
                    require("static IPv4" in result and ("Omit --installed" in result or "nixith system save NAME" in result),
                            "static IPv4 should not silently become DHCP")
                    require(command(c, "test ! -e address && echo clean") == "clean", "partial project saved")
                    require(command(c, "nixith system save base") == saved("base"), "base image export failed")
                    require(command(c, "nixith system plan base/next.nith") == VANILLA, "base project changed")
                    c.snapshot("static-export")
                    if SYSTEM_R17 or os.environ.get("NIXITH_SYSTEM_R9") == "1" or os.environ.get("NIXITH_SYSTEM_R10") == "1":
                        result = command(c, "nixith system save --draft address")
                        require("static IPv4" in result and command(c, "test ! -e address && echo clean") == "clean",
                                "draft export must not invent a static preset")
                    if PRESET:
                        require("personal fd,jq fd,jq" in report, "package defaults were lost")
                        packages = command(c, "nixith system packages base/next.nith")
                        require("+ fd\n+ jq" in packages and "+ tree" not in packages, "wrong prospective packages")
                    if PRESET or os.environ.get("NIXITH_SYSTEM_R6") == "1":
                        difference = command(c, "nixith system plan --installed base/next.nith")
                        require("~ network  static -> dhcp" in difference
                                and not any(line.count(".") >= 3 for line in difference.splitlines()),
                                "expected a comparison of modes without private addresses")
                        c.snapshot("static-plan")
                        print("PASS compared installed network mode without exposing a fixed address")
                    print("PASS static IPv4 requires explicit export, image project still available")
                    if SYSTEM_R17 or os.environ.get("NIXITH_SYSTEM_R10") == "1":
                        export_static(work, c)
            require(command(c, "cat locale") == "ru_RU.UTF-8 us,de", "locale or keymap missing in foot")
            require(command(c, "cat key") == "z", "the second layout did not reach IWC")
            require(command(c, "echo $LANG $LANGUAGE $LC_ALL") == "ru_RU.UTF-8 ru ru_RU.UTF-8", "locale not applied")
            require(command(c, "busybox test -f $LOCPATH/ru_RU.utf8/LC_TIME && echo ok") == "ok", "locale data missing")
            require(command(c, "busybox awk -F: '$3==1000{print length($5)}' /etc/passwd") in ("12", "23"),
                    "missing UTF-8 account name")
            expected = "eth0: 10.0.2.33/24 (static)\nGateway: 10.0.2.2\nDNS: 10.0.2.3"
            require(command(c, "net wait") == expected, "static IP missing")
            require("default via 10.0.2.2 dev eth0" in command(c, "ip route"), "no static route")
            require(command(c, "cat /etc/resolv.conf") == "nameserver 10.0.2.3", "no static resolver")
            require("eth0: down" in command(c, "net down"), "cannot stop static interface")
            require("10.0.2.33" not in command(c, "ip addr show dev eth0"), "IP survived stop")
            require(command(c, "net up") == expected, "static IP lost on reconnect")
            require(command(c, "net renew") == expected, "cannot reapply static IP")
            require("generation 1 verified" in command(c, "nit verify"), "draft activated without consent")
            c.snapshot("settings")
            print("PASS GTK-free IWC, foot locale and German keymap, static IPv4, route and resolver, inactive draft")


if __name__ == "__main__":
    entry(__doc__, run)
