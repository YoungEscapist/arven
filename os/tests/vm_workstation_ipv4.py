#!/usr/bin/env python3
"""Install the public System r10 static project; optionally override it in the wizard."""
from contextlib import ExitStack
import os
import time

import console_text
from installer_guest import keys, start
from vm_console_install import command, entry, require, shutdown
from vm_workstation import Workstation
from vm_workstation_desktop import panel, wait_frame
from vm_workstation_tools import NOTICE, UUTILS_COUNT, VANILLA, saved

ADDRESS = "10.0.2.33/24 10.0.2.2 10.0.2.3"
STATIC = "eth0: 10.0.2.33/24 (static)\nGateway: 10.0.2.2\nDNS: 10.0.2.3"
MODE = os.environ.get("NIXITH_IPV4_TEST", "static")


def setup(c, args, password, phrase):
    require(start(c, args, english=False), "Russian Workstation installer expected")
    aliases = {}
    console_text.load_installer_font(aliases=aliases)
    glyphs = str.maketrans(aliases)

    def visit(sequence, match, timeout=40):
        keys(c, sequence)
        return c.wait(match.translate(glyphs), timeout=timeout)

    visit("ret", "Язык и время")
    system = visit("f10", "Параметры системы")
    require("Статический IP".translate(glyphs) in system and "IWC" in system, "missing static default")
    c.snapshot("static-default")
    visit("down down down down ret", "Задать свой адрес")
    fields = visit("ret", "Все три поля обязательны")
    require(all(word in fields for word in ADDRESS.split()), "incomplete fixed address fields")
    c.snapshot("static-fields")
    visit("esc", "Параметры системы")
    if MODE != "static":
        visit("ret", "Задать свой адрес")
        visit("up up ret" if MODE == "dhcp" else "up ret", "Параметры системы")
    visit("f10", "Программы и профиль Nith")
    visit("f10", "Выберите диск")
    visit("ret", "Пароль для входа")
    c.line(password)
    visit("", "Введено")
    c.line(password)
    visit("", "Фраза разблокировки диска")
    c.line(phrase)
    visit("", "Введено")
    c.line(phrase)
    plan = visit("", "Проверьте установку")
    for item in ("Europe/Moscow", "ru_RU.UTF-8", "US,DE", "IWC", "LUKS2 + ext4",
                 "hello, ripgrep, jq, fd", "install vda"):
        require(item.translate(glyphs) in plan, f"plan is missing {item!r}")
    require(("10.0.2." in plan) == (MODE == "static") and password not in plan and phrase not in plan,
            "stale address or unexpected input echo")
    if MODE == "static":
        require(ADDRESS in plan, "the plan dropped part of the address")
    c.snapshot("static-review")
    c.line("install vda")
    visit("", "Идёт запись")
    visit("", "Установка завершена", timeout=350 if args.tcg else 120)
    shutdown(c)
    print(f"PASS static fields loaded from Nith, {MODE} confirmed without retyping an address", flush=True)


def run(work, args):
    require(MODE in ("static", "dhcp", "manual"), "unsupported network mode")
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in ((1, 2) if MODE == "static" else (1,)):
            with machine.guest(network=True, restricted=True, desktop=True) as c:
                if boot == 1:
                    plan = c.wait("Type view, apply or Enter to keep a draft", timeout=130 if args.tcg else 65)
                    require("+ fd\n+ jq" in plan and "+ tree" not in plan, "lost package preset")
                    c.line("")
                wait_frame(c, "desktop", panel, timeout=120 if args.tcg else 65)
                time.sleep(0.3)
                c.monitor.key("f12")
                c.wait("Returned to the console.")
                c.wait("nixith>")

                def get(cmd):
                    return command(c, cmd).removesuffix("demo@nixith-next").rstrip()

                require(get("uname -r") == "7.4.0" and get("cat /proc/1/comm") == "ninit", "wrong guest")
                report = " ".join(get("nixith system").split())
                count = max(79, UUTILS_COUNT)
                require(f"network static {MODE}" in report and "10.0.2." not in report and
                        "keyboard us,de us,de" in report and f"uutils {count} commands" in report, "wrong settings")
                if MODE == "static":
                    require(get("net wait") == STATIC, "the installed address changed")
                    require("default via 10.0.2.2 dev eth0" in get("ip route"), "missing gateway")
                    require(get("cat /etc/resolv.conf") == "nameserver 10.0.2.3", "missing DNS")
                    if boot == 1:
                        require(get("nixith system save --installed --include-ipv4 clone") == saved("clone"),
                                "static export unavailable")
                        require(get("nixith system plan clone/next.nith") == VANILLA, "export changed settings")
                        require(get("a=/etc/nixith/system") == "", "variable")
                        for filename in ("next.nith", "workstation.nith", "etc/passwd", "etc/group"):
                            require(get(f"busybox cmp $a/{filename} clone/{filename} && echo same") == "same",
                                    "rebuilt project changed after second export")
                    else:
                        require(get("nixith system plan --installed clone/next.nith")
                                == "No changes to the installed configuration.\n" + NOTICE,
                                "lost choices on reboot")
                else:
                    require(get("test ! -e /run/nixith-settings/ipv4 && echo absent") == "absent",
                            "preserved an overridden static setting")
                    if MODE == "dhcp":
                        acquired = get("net wait")
                        require("eth0: 10.0.2." in acquired and "(static)" not in acquired and "10.0.2.33/" not in acquired,
                                "DHCP did not replace fixed address")
                    else:
                        require("eth0: down" in get("net status"), "manual mode brought up Ethernet")
                    require(get("nixith system save --installed clone") == saved("clone"), "export unavailable")
                    require(get("nixith system plan clone/next.nith")
                            == f"~ network  static -> {MODE}\n" + NOTICE, "unexpected change")
                    require(get("busybox grep -c '10.0.2.' clone/next.nith") == "0", "address copied into override")
                require("generation 1 verified" in get("nit verify"), "personal selection activated implicitly")
                c.snapshot("imported-" + str(boot))
                print(f"PASS boot {boot}, {MODE}, re-export and package state in an independent installation", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
