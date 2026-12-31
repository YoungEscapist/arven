#!/usr/bin/env python3
"""Install the unified Next project and regenerate the selection as the ordinary user."""
from contextlib import ExitStack

from installer_guest import credentials, keys, start
from vm_console_install import command, entry, require, shutdown
from vm_workstation import Workstation


def setup(c, args, password, phrase):
    require(start(c, args), "Next TUI expected")
    keys(c, "ret")
    c.wait("Language and time")
    keys(c, "f10")
    system = c.wait("System preferences")
    require("nixith-next" in system and "Console" in system, "missing Nith installer suggestions")
    c.snapshot("system")
    keys(c, "f10")
    c.wait("Software and Nith profile")
    keys(c, "f10")
    c.wait("Choose a disk")
    c.wait("/dev/vda")
    c.line("vda")
    plan = credentials(c, password, phrase)
    require("demo@nixith-next" in plan and "Console" in plan, "Nith defaults changed on review")
    c.snapshot("confirm")
    c.line("install vda")
    c.wait("Installation complete", timeout=350 if args.tcg else 110)
    shutdown(c)
    print("PASS Nith hostname and desktop visible in preferences and on final confirmation")


def inspect_project(c, check, prompt, boot):
    check("nixith system source", "/etc/nixith/system/next.nith")
    report = command(c, "nixith system").removesuffix(prompt).rstrip()
    c.snapshot(f"report-{boot}")
    for row in ("hostname nixith-next nixith-next", "desktop console console", "language ru en",
                "locale ru_RU.UTF-8 ru_RU.UTF-8", "timezone Europe/Moscow Europe/Moscow",
                "keyboard us,ru us,ru", "network dhcp dhcp", "uutils 59 commands in image, enabled",
                "Access doas-rs simulator (3 rules)"):
        require(row in " ".join(report.split()), f"missing {row} in report: {report!r}")
    check("nixith system plan $p", "No changes to the image configuration.\n"
          "Preview only. System and personal profile unchanged.")
    if boot == 1:
        check("busybox cp -r /etc/nixith/system mine")
        check("busybox cp profile.nith before")
        check("s=mine/next.nith")
        check("busybox sed -i s/nixith-next/sparrow/ $s")
        check("busybox sed -i s/Europe.Moscow/UTC/ $s")
        check("busybox sed -i s/dhcp/manual/ $s")
        check("busybox sed -i 's/arch, //' $s")
        check("busybox sed -i /permit/s/uname/printenv/ $s")
    else:
        check("s=mine/next.nith")
    check("nixith system plan $s", "~ hostname  nixith-next -> sparrow\n"
          "~ timezone  Europe/Moscow -> UTC\n~ network  dhcp -> manual\n- uutils  arch\n"
          "~ access  rules changed in doas-rs simulator (3 rules)\n"
          "Preview only. System and personal profile unchanged.")
    c.snapshot(f"diff-{boot}")
    check("busybox cmp before profile.nith && echo same", "same")
    check("command -v arch", "/libexec/uutils/arch")
    check("busybox hostname", "nixith-next")
    if boot == 1:
        check("busybox cp -r mine broken")
        check("b=broken/next.nith")
        check("busybox sed -i s/us,ru/us,xx/ $b")
        check("nixith system plan $b 2>/dev/null || echo invalid", "invalid")
        check("busybox cp $s $b")
        check("busybox sed -i s/3600s/3000s/ broken/workstation.nith")
        check("nixith system plan $b 2>/dev/null || echo graph", "graph")
        check("nixith system apply $s 2>/dev/null || echo refused", "refused")
        check("busybox cmp before profile.nith && echo same", "same")
    print(f"PASS boot {boot}, verified Nith defaults, effective choices and local preview with no apply")


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in (1, 2):
            # The explicit preference in the system file overrides the launch hint.
            with machine.guest(desktop=True) as c:
                prompt = "demo@nixith-next"
                c.wait(prompt + " nixith>", timeout=90 if args.tcg else 35)

                def check(cmd, expected=""):
                    text = command(c, cmd).removesuffix(prompt).rstrip()
                    require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")

                check("uname -r", "7.4.0")
                check("cat /proc/1/comm", "ninit")
                check("id -u", "1000")
                check("busybox hostname", "nixith-next")
                check("cat /run/nixith-settings/desktop", "console")
                check("p=/etc/nixith/system/next.nith")
                check('test -r "$p" && test ! -w "$p" && echo ready', "ready")
                inspect_project(c, check, prompt, boot)
                if boot == 1:
                    check("nith system --no-packages $p out && echo built", "built")
                    check("nith compile /etc/nixith/console.nith units && echo ok", "ok")
                    check("test ! -e out/nit.lock && echo local", "local")
                else:
                    check("nith system --no-packages $p again && echo built", "built")
                    check("busybox cmp out/settings again/settings && echo same", "same")
                    check("busybox cmp out/services/plan again/services/plan && echo ok", "ok")
                check("busybox cmp units/plan out/services/plan && echo same", "same")
                for name in ("access", "uutils"):
                    check(f"f=etc/nixith/{name}.plan")
                    check("busybox cmp out/$f /$f && echo same", "same")
                check("doas-rs check", "valid simulation: doas-rs (3 rules)")
                # A uutils selection cannot stand in for the access plan.
                check("doas-rs preview-self out/etc/nixith/uutils.plan", "deny: unknown policy version")
                check("f=out/etc/nixith/access.plan")
                check("doas-rs preview-self $f -- /bin/sh",
                      "proposal only: uid=1000 (not applied)\ndeny: explicit deny")
                check("command -v sha512sum", "/libexec/uutils/sha512sum")
                check("sha256sum -c /etc/nixith/nit.sha256", "/bin/nit: OK")
                check("id -u", "1000")
                c.snapshot(f"system-{boot}")
                print(f"PASS boot {boot}, system project, graph, exact plans, console default, UID and offline nit")


if __name__ == "__main__":
    entry(__doc__, run)
