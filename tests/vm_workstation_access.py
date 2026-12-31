#!/usr/bin/env python3
"""Check that the policy simulator is read-only before and after a profile transaction."""
from contextlib import ExitStack
import os
import re

from vm_console_install import command, entry, require
from vm_workstation import Workstation


def preview_project(check, login, boot):
    if boot == 1:
        check("mkdir -p sample/etc", "")
        check("cp /etc/passwd sample/etc/passwd", "")
        check("USER=other doas-rs example-self >sample/test.nith", "")
    check(f"""busybox grep -c '"{login}"' sample/test.nith""", "2")
    check("nith access sample/test.nith >mine.plan", "")
    label = "proposal only: uid=1000 (not applied)\n"
    check("doas-rs preview-self mine.plan", label +
          'simulation: doas-rs uid=1000 (no execution)\n'
          'authenticate root ["/bin/id", "-u"]\n'
          'deny root ["/bin/sh"]')
    check("doas-rs preview-self mine.plan -- /bin/id -u", label +
          "simulation: doas-rs: exact rule, authentication required (not executed)")
    check("echo $?", "0")
    check("doas-rs preview-self mine.plan -- /bin/id -u -g", label + "deny: arguments differ")
    check("doas-rs preview-self mine.plan -- /bin/sh", label + "deny: explicit deny")
    check("echo $?", "1")
    check("id -u", "1000")
    print(f"PASS boot {boot}, {login} created a private example, checked exact arguments and a denial")


def compare_project(check, boot):
    if boot == 1:
        check("mkdir -p example/etc", "")
        check("cp /etc/passwd example/etc/passwd", "")
        check("p=example/system.nith", "")
        for i, line in enumerate((
                'system { hostname = "example" init = ninit',
                'etc = ["passwd"] access = { provider = doas-rs',
                'permit = [["demo", "root", "/bin/id", "-u"]]',
                'deny = [["demo", "root", "/bin/sh"]] } }',
                'target boot {}')):
            check(f"echo '{line}' {'>>' if i else '>'}$p", "")
    check("nith access example/system.nith >next.plan", "")
    compare = 'simulation: diff-self uid=1000 (no execution)'
    check("doas-rs diff-self next.plan", compare + '\n- authenticate root ["/bin/uname", "-r"]')
    check("echo $?", "1")
    check("doas-rs diff-self /etc/nixith/access.plan", compare)
    check("echo $?", "0")
    check("doas-rs diff-self /etc/passwd", "deny: unknown policy version")
    check("echo $?", "2")
    check("doas-rs explain-self -- /bin/uname -r",
          "simulation: doas-rs: exact rule, authentication required (not executed)")
    print(f"PASS boot {boot}, diff-self with private Nith project, 0/1/2 codes, unchanged installed plan")


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack)
        for boot in (1, 2):
            with machine.guest() as c:
                def check(cmd, expected):
                    result = command(c, cmd)
                    require(result == expected, f"{cmd} returned {result!r}")

                check("uname -r", "7.4.0")
                check("cat /proc/1/comm", "ninit")
                check("id -u", "1000")
                require(re.fullmatch(r"NoNewPrivs:\s+1", command(c, "busybox grep NoNewPrivs /proc/self/status")),
                        "user session must retain NoNewPrivs")
                check("stat -c '%u %a' /etc/nixith/access.plan", "0 444")
                check("stat -c '%u %a' /bin/doas-rs", "0 755")
                check("test ! -w /etc/nixith/access.plan && echo sealed", "sealed")
                check("command -v sudo || echo absent", "absent")
                check("doas-rs check", "valid simulation: doas-rs (3 rules)")
                check("doas-rs explain demo root -- /bin/id -u",
                      "simulation: doas-rs: exact rule, authentication required (not executed)")
                check("doas-rs explain demo root -- /bin/id -u -g", "deny: arguments differ")
                check("doas-rs explain demo root -- /bin/sh", "deny: explicit deny")
                check("USER=admin doas-rs explain admin root -- /bin/id -u", "deny: unknown subject")
                if os.environ.get("NIXITH_EXPECT_SELF") == "1":
                    check("USER=other doas-rs explain-self -- /bin/id -u",
                          "simulation: doas-rs: exact rule, authentication required (not executed)")
                    check("doas-rs explain-self -- /bin/sh", "deny: explicit deny")
                    check("doas-rs explain-self -- /bin/id -u ''", "deny: arguments differ")
                if os.environ.get("NIXITH_EXPECT_R3") == "1":
                    check("sha256sum -c /etc/nixith/nit.sha256", "/bin/nit: OK")
                    check("stat -c '%u %a' /etc/nixith/nit.sha256", "0 444")
                    check("test ! -e /bin/verdict-probe && echo absent", "absent")
                    check("test ! -e /etc/pam.d/nx-doas && echo absent", "absent")
                    check("test ! -e /libexec/nixith/identity && echo absent", "absent")
                    check("USER=other doas-rs list-self",
                          'simulation: doas-rs uid=1000 (no execution)\n'
                          'authenticate root ["/bin/id", "-u"]\n'
                          'deny root ["/bin/sh"]\n'
                          'authenticate root ["/bin/uname", "-r"]')
                    print(f"PASS boot {boot}, offline nit digest, list-self and no PAM verifier")
                if os.environ.get("NIXITH_EXPECT_R4") == "1":
                    compare_project(check, boot)
                if os.environ.get("NIXITH_EXPECT_R5") == "1":
                    preview_project(check, "demo", boot)
                    check("doas-rs check", "valid simulation: doas-rs (3 rules)")
                check("id -u", "1000")
                c.snapshot(f"policy-{boot}")
                if boot == 1:
                    require("Package generation 2" in command(c, "nixith apply demo"), "profile activation")
                else:
                    require("generation 2 verified" in command(c, "nit verify"), "cold boot retention")
                    require("Package generation 1" in command(c, "nixith rollback"), "profile rollback")
                check("doas-rs check", "valid simulation: doas-rs (3 rules)")
                check("id -u", "1000")
                if os.environ.get("NIXITH_EXPECT_SELF") == "1":
                    check("doas-rs explain-self -- /bin/uname -r",
                          "simulation: doas-rs: exact rule, authentication required (not executed)")
                    print(f"PASS boot {boot}, explain-self follows UID across profile switch")
                print(f"PASS boot {boot}, read-only proposal, UID 1000, NoNewPrivs, exact args and profile change")


if __name__ == "__main__":
    entry(__doc__, run)
