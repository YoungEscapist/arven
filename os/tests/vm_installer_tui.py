#!/usr/bin/env python3
"""Check all setup preferences on a private disk through two cold workstation boots."""
from contextlib import ExitStack
import os

from installer_guest import credentials, keys, start
from vm_console_install import command, entry, require, shutdown
from vm_workstation import Workstation
from vm_workstation_access import preview_project
from vm_workstation_tools import (
    DIRECT_ACCESS, NOTICE, SYSTEM_R5, SYSTEM_R6, SYSTEM_R7, SYSTEM_R8, SYSTEM_R9,
    SYSTEM_R16, UUTILS_COUNT, exported, inspect_direct_access, saved,
)


TOOLS = os.environ.get("NIXITH_SYSTEM_TOOLS") == "1"


def setup(c, args, password, phrase):
    require(start(c, args, english=False), "TUI image expected")
    c.snapshot("welcome")
    if os.environ.get("NIXITH_DEFAULT_EN") == "1":
        require("Start installation" in c.text(), "Nith English preference was not applied")
    else:
        keys(c, "tab")
    c.wait("Start installation")
    keys(c, "f1")
    c.wait("Before you start")
    c.snapshot("help")
    keys(c, "esc")
    c.wait("Start installation")
    keys(c, "ret down ret")
    c.wait("Search by city")
    c.line("Moscow")
    c.wait("Europe/Moscow")
    keys(c, "down right")
    c.wait("IWC keyboard")
    c.snapshot("region")
    keys(c, "f10 ret")
    c.wait("Local account")
    c.line("root")
    c.wait("Check the name")
    keys(c, "esc")
    c.wait("System preferences")
    keys(c, "ret")
    c.wait("Local account")
    c.line("anna")
    c.wait("anna")
    keys(c, "down ret")
    c.wait("Rules")
    c.line("-bad")
    c.wait("Check the name")
    # Cancel and replace the old value, then save.
    keys(c, "esc")
    c.wait("System preferences")
    keys(c, "ret")
    c.wait("Rules")
    c.line("mintbox")
    c.wait("mintbox")
    # The Tools project already selects the console.
    direction = "" if TOOLS else "right" if os.environ.get("NIXITH_DEFAULT_IWC") == "1" else "left"
    keys(c, f"down down {direction} down right down right")
    c.wait("BusyBox")
    c.snapshot("system")
    if SYSTEM_R7:
        keys(c, "f10")
        page = " ".join(c.wait("Software and Nith profile").split())
        require(all(item in page for item in ("jq [+]", "fd [+]", "tree [ ]")), "wrong first-login preset")
        c.snapshot("preset")
        keys(c, "down down spc")
    else:
        keys(c, "f10 spc down spc down spc")
    require(c.wait("Show a directory tree").count("[+]") == 3, "missing package choices")
    c.snapshot("packages")
    keys(c, "f10")
    c.wait("Choose a disk")
    keys(c, "f5")
    c.wait("/dev/vda")
    c.snapshot("disks")
    keys(c, "ret")
    c.wait("Login password")
    c.snapshot("access")
    plan = credentials(c, password, phrase)
    for value in ("anna@mintbox", "Europe/Moscow  /  EN  /  US", "Console  /  manual  /  BusyBox",
                  "jq", "fd", "tree"):
        require(value in plan, f"plan does not contain {value}")
    require("US,RU" not in plan, "IWC keyboard selection ignored")
    c.snapshot("plan")
    c.line("install vdb")
    c.wait("Confirmation did not match")
    c.snapshot("mismatch")
    c.line("install vda")
    c.wait("Installing NixithOS Next")
    c.snapshot("writing")
    c.wait("Installation complete", timeout=350 if args.tcg else 110)
    c.snapshot("complete")
    shutdown(c)
    print("PASS language, help, time zone filter, account input, manual Ethernet, three packages and target confirmation")


def run(work, args):
    prompt = "anna@mintbox nixith>"

    def check(c, cmd, expected=None):
        output = command(c, cmd).removesuffix("anna@mintbox").rstrip()
        if expected is not None:
            require(output == expected, f"{cmd}: expected {expected!r}, got {output!r}")
        return output

    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in (1, 2):
            # Force --desktop in the VM: the explicit console preference wins.
            with machine.guest(network=True, restricted=True, desktop=True) as c:
                if boot == 1:
                    plan = c.wait("Type view, apply or Enter to keep a draft", timeout=60)
                    require(all("+ " + name in plan for name in ("fd", "tree", "jq")), "wrong first plan")
                    c.snapshot("first-plan")
                    c.line("apply")
                    c.wait("Personal profile active")
                first = c.wait(prompt)
                require(("First login" in first) == (boot == 1), "first review was repeated or skipped")
                check(c, "busybox id -un", "anna")
                if os.environ.get("NIXITH_SYSTEM_R18") == "1":
                    check(c, "echo $SHELL", "/bin/brush")
                    check(c, "busybox readlink /proc/$$/exe", "/bin/brush")
                    check(c, "busybox awk -F: '$1==\"anna\"{print $7}' /etc/passwd", "/bin/brush")
                    check(c, "echo $BRUSH_VERSION", "0.5.0")
                if os.environ.get("NIXITH_EXPECT_ACCESS") == "1":
                    check(c, "busybox id -u", "1000")
                    for subject in ("demo", "anna"):
                        check(c, f"doas-rs explain {subject} root -- /bin/id -u",
                              "deny: subject and uid do not match the account database")
                    if os.environ.get("NIXITH_EXPECT_SELF") == "1":
                        check(c, "doas-rs explain-self -- /bin/id -u",
                              "deny: subject and uid do not match the account database")
                    if os.environ.get("NIXITH_EXPECT_R3") == "1":
                        check(c, "doas-rs list-self", "deny: subject and uid do not match the account database")
                    if os.environ.get("NIXITH_EXPECT_R4") == "1":
                        check(c, "doas-rs diff-self /etc/nixith/access.plan",
                              "deny: subject and uid do not match the account database")
                    if os.environ.get("NIXITH_EXPECT_R5") == "1":
                        preview_project(lambda cmd, expected: check(c, cmd, expected), "anna", boot)
                        check(c, "doas-rs check", "deny: subject and uid do not match the account database")
                        c.snapshot(f"renamed-policy-{boot}")
                    check(c, "doas-rs check >/dev/null 2>&1 || echo $?", "2")
                    print(f"PASS boot {boot}, renamed account did not inherit demo policy", flush=True)
                if SYSTEM_R16:
                    c.line("clear")
                    health = check(c, "nixith system doctor; echo $?")
                    require(health.count("[!!]") == 2 and health.count("[ok]") == 9
                            and "Account differs from access rules" in health
                            and ("network=manual  utilities=busybox  shell=brush"
                                 if os.environ.get("NIXITH_SYSTEM_R18") == "1"
                                 else "network=manual  shell=busybox") in health
                            and health.endswith("\n1") and all(word not in health
                                for word in ("anna", "demo", "mintbox", "/bin/")),
                            f"unexpected account diagnostic: {health!r}")
                    c.snapshot(f"renamed-doctor-{boot}")
                    print(f"PASS boot {boot}, account discrepancy without names or commands", flush=True)
                if DIRECT_ACCESS:
                    inspect_direct_access(lambda cmd, expected: check(c, cmd, expected), "anna", boot)
                    if boot == 1:
                        c.snapshot("renamed-rules")
                if os.environ.get("NIXITH_DEFAULT_IWC") == "1":
                    check(c, "cat /run/nixith-settings/desktop", "console")
                    check(c, "command -v doas-rs || echo disabled", "disabled")
                    check(c, "p=/etc/nixith/system/next.nith", "")
                    check(c, "busybox grep -c 'desktop = iwc' $p", "1")
                    if os.environ.get("NIXITH_DEFAULT_EN") == "1":
                        report = check(c, "nixith system")
                        c.snapshot(f"overrides-{boot}")
                        for row in ("hostname nixith mintbox", "desktop iwc console", "language en en",
                                    "timezone UTC Europe/Moscow", "keyboard us,ru us", "network dhcp manual",
                                    "uutils 3 commands in image, BusyBox selected", "Access disabled"):
                            require(row in " ".join(report.split()), f"missing {row}: {report!r}")
                    print(f"PASS boot {boot}, TUI overrode Nith defaults without changing the project")
                check(c, "busybox hostname", "mintbox")
                language = "ru" if TOOLS else "en"
                check(c, 'echo "$USER $LOGNAME $HOME $LANGUAGE"', f"anna anna /home/anna {language}")
                if TOOLS:
                    if boot == 1:
                        check(c, "nixith system save --installed local", saved("local"))
                    report = " ".join(check(c, "nixith system").split())
                    delta = "~ utilities  (wizard) -> busybox\n" if "utilities (wizard) busybox" in report else ""
                    if SYSTEM_R5:
                        require("utilities uutils busybox" in report, "missing installed BusyBox override")
                        require(f"uutils {UUTILS_COUNT} commands in image, BusyBox selected" in report, "applet list changed")
                        check(c, "cat /run/nixith-settings/utilities", "busybox")
                        check(c, "busybox grep -c 'utilities = busybox' local/next.nith", "1")
                        check(c, "busybox test -x /libexec/uutils/dir && echo kept", "kept")
                        delta = "~ utilities  uutils -> busybox\n"
                    if SYSTEM_R7:
                        require("personal fd,jq fd,jq,tree" in report, "wrong TUI selection in system report")
                        check(c, "cat /run/nixith-settings/personal", "fd,jq,tree")
                        check(c, "nixith system packages local/next.nith",
                              "First-login extras  fd,jq,tree\nNo changes to the current package selection.\n" + NOTICE)
                        check(c, "nixith system packages /etc/nixith/system/next.nith",
                              "First-login extras  fd,jq\n- tree\n" + NOTICE)
                        if SYSTEM_R8:
                            if boot == 1:
                                plan = check(c, "nixith system packages --draft /etc/nixith/system/next.nith")
                                require("  - tree" in plan.splitlines() and NOTICE in plan, "bad draft preview")
                                stage = check(c, "nixith system packages --stage /etc/nixith/system/next.nith")
                                require("Updated ~/profile.nith only" in stage, "cannot stage under new login")
                            if SYSTEM_R9:
                                if boot == 1:
                                    check(c, "nixith system save --draft pending", exported("pending", "fd,jq"))
                                check(c, "nixith system diff local/next.nith pending/next.nith",
                                      "~ personal  fd,jq,tree -> fd,jq\n" + NOTICE)
                                check(c, "busybox cmp pending/etc/passwd local/etc/passwd && echo template", "template")
                            check(c, "command -v tree >/dev/null && echo active", "active")
                            require("- tree" in check(c, "nixith plan").splitlines(), "renamed draft was lost")
                            check(c, "doas-rs check >/dev/null 2>&1 || echo $?", "2")
                            print(f"PASS boot {boot}, anna keeps a distinct pending edit and no demo privilege")
                        delta += "~ personal  fd,jq -> fd,jq,tree\n"
                        print(f"PASS boot {boot}, anna overrode the Nith package selection and explicitly applied it")
                    check(c, "nixith system plan ~/local/next.nith",
                          "~ hostname  nixith-next -> mintbox\n~ language  ru -> en\n"
                          "~ keyboard  us,ru -> us\n~ network  dhcp -> manual\n" + delta + NOTICE)
                    check(c, "busybox cmp local/etc/passwd /etc/nixith/system/etc/passwd && echo template", "template")
                    check(c, "busybox cmp ~/local/next.nith /home/demo/local/next.nith && echo ok", "ok")
                    c.snapshot(f"renamed-export-{boot}")
                    if SYSTEM_R5 and boot == 1:
                        c.snapshot("renamed")
                    if SYSTEM_R6:
                        check(c, "nixith system plan --installed local/next.nith",
                              "No changes to the installed configuration.\n" + NOTICE)
                        check(c, 'echo \'echo "$HOME"\' | nixith system shell local/next.nith', "/home/anna")
                        check(c, "s=/etc/nixith/system/next.nith", "")
                        check(c, "echo 'expr 5 + 6' | nixith system shell $s", "11")
                        child = check(c, "echo 'cat --version' | nixith system shell $s")
                        require("uutils" in child, "explicit uutils choice was not tried")
                        check(c, "echo 'exit 37' | nixith system shell $s; echo $?", "37")
                        check(c, "command -v dir || echo original", "original")
                        print(f"PASS boot {boot}, renamed home, BusyBox parent and private uutils shell")
                    print(f"PASS boot {boot}, TUI choices saved under the renamed home with the image template")
                check(c, "busybox date +%Z", "MSK")
                check(c, "cat /run/nixith-settings/keyboard", "us")
                check(c, "cat /proc/1/comm", "ninit")
                check(c, "uname -r", "7.4.0")
                require("uutils" not in check(c, "cat --version 2>&1"), "utility choice ignored")
                require("generation 2 verified" in check(c, "nit verify"), "profile activation did not persist")
                check(c, "echo 42 | jq .", "42")
                require("fd " in check(c, "fd --version"), "fd unavailable")
                require("tree " in check(c, "tree --version"), "tree unavailable")
                require("eth0: down" in check(c, "net status"), "manual mode used DHCP on boot")
                if boot == 1:
                    require("10.0.2.15/24" in check(c, "net up"), "manual DHCP did not work")
                    check(c, "echo ok >marker", "")
                else:
                    check(c, "cat marker", "ok")
                    require("Package generation 1" in check(c, "nixith rollback"), "profile did not roll back")
                    require("generation 1 verified" in check(c, "nit verify"), "rollback did not verify")
                c.snapshot(f"settings-{boot}")
                print(f"PASS boot {boot}, account, zone, session, keyboard, manual Ethernet, software and state")


if __name__ == "__main__":
    entry(__doc__, run)
