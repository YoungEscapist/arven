#!/usr/bin/env python3
"""Check installed audit-self comparisons on disposable System media."""
from contextlib import ExitStack
import os

from vm_console_install import command, entry, require
from vm_workstation import Workstation, installed_prompt
from vm_workstation_personal import setup
from vm_workstation_tools import audit


PROMPT = "demo@nixith-next"
INSTALLED = "Installed vs proposed"
NITH = "Nith: system.access only (imports ignored)"
PAIR = "Nith  two proposals, system.access only (imports ignored)"
INVALID_REQUEST = "deny: invalid request, use --help"
PRIVATE = ("demo", "root", "/bin/", "/home/", "-u", "private-arg", "audit-fired")


def report(scope, grids, axes, auth, deny, provider="doas-rs"):
    before, after = grids
    paths, vectors = axes
    kept, gained, lost = auth
    same, changed = deny
    different = bool(gained or lost or changed or provider != "doas-rs")
    return (f"{scope}\n"
            f"Simulation only  uid=1000  provider=doas-rs -> {provider}\n"
            f"Rust + Rattle  before={before}  after={after}  engine-mismatches=0\n"
            f"Joint cases={paths * vectors}  paths={paths}  vectors={vectors}  (including unlisted)\n"
            f"authenticate  kept={kept}  gained={gained}  lost={lost}\n"
            f"deny  same={same}  reason-changed={changed}\n"
            f"policy-changed={str(different).lower()}")


def changed_requests(summary, other_denials, *rows):
    return "\n".join((summary, f"Changed requests  listed={len(rows)}  other-denials={other_denials}",
                      *rows))


def maximum(c, invoke):
    """Generate two full, disjoint grids using the signed-in account."""
    def expect(cmd, wanted="", status=0):
        result = invoke(cmd + "; echo $?")
        value = f"{wanted}\n{status}" if wanted else str(status)
        require(result == value, f"maximum grid {cmd}: {result!r}, expected {value!r}")

    expect("mkdir -m 700 grid && cd grid")
    expect("doas-rs example-self >base")
    expect("s='busybox sed'")
    expect("$s '/permit/,$d' base >head")
    expect("echo 'permit = [' >>head")
    expect("seq 64 >numbers")
    expect("""r='s@.*@["demo","root","/bin/c&","x&"],@'""")
    expect("$s \"$r\" numbers | $s '$s/,$//' >rows")
    expect("cat head rows >left; echo '] } }' >>left")
    expect("""$s 's@/c@/d@g;s@"x@"y@g' left >right""")
    expect("pair='doas-rs audit-self --between-nith'")
    wanted = report(PAIR, (4225, 4225), (129, 129), (0, 64, 64), (129, 16384))
    expect("$pair left right", wanted, 1)
    c.snapshot("maximum")
    if os.environ.get("NIXITH_SYSTEM_R15") == "1":
        expect("d='doas-rs audit-self --changes'")
        expect("$d --between-nith left right >listed", status=1)
        expect("wc -l <listed", "136")
        expect("head -n 9 listed | tail -n 1", 'authenticate -> command  ["/bin/c1", "x1"]')
        expect("head -n 72 listed | tail -n 2",
               'authenticate -> command  ["/bin/c8", "x8"]\n'
               'authenticate -> command  ["/bin/c9", "x9"]')
        expect("head -n 73 listed | tail -n 1", 'command -> authenticate  ["/bin/d1", "y1"]')
        expect("tail -n 1 listed", 'command -> authenticate  ["/bin/d9", "y9"]')
        expect("head -n 8 listed", f"{wanted}\nChanged requests  listed=128  other-denials=16384")
        c.snapshot("listed-maximum")
    expect("cd ..")
    print("PASS 64 disjoint rules per side, 8450 engine replies, 16641 joint cases", flush=True)


def inspect(c):
    def check(cmd, expected="", status=0, *, summary=False):
        text = command(c, f"{cmd}; echo $?").removesuffix(PROMPT).rstrip()
        if summary:
            require(not any(value in text for value in PRIVATE), f"policy details in {cmd!r}")
        result = f"{expected}\n{status}" if expected else str(status)
        require(text == result, f"{cmd}: {text!r}, expected {result!r}")

    check("id -u", "1000")
    check("command -v doas-rs", "/bin/doas-rs")
    check("umask 077")
    check("p=/etc/nixith/access.plan")
    check("s=/etc/nixith/system/next.nith")
    check("a='doas-rs audit-self'")
    check("$a", audit(), summary=True)
    c.snapshot("installed-audit")

    installed = report(INSTALLED, (16, 16), (4, 4), (2, 0, 0), (14, 0))
    same_nith = report(f"{INSTALLED}\n{NITH}", (16, 16), (4, 4), (2, 0, 0), (14, 0))
    check("$a --compare $p", installed, summary=True)
    check("$a --compare --nith $s", same_nith, summary=True)
    c.snapshot("installed-compare")

    check("doas-rs example-self >base")
    check("doas-rs example-self --provider sudo-rs >sudo")
    smaller = report(f"{INSTALLED}\n{NITH}", (16, 9), (4, 4), (1, 0, 1), (11, 3))
    check("$a --compare --nith base", smaller, 1, summary=True)
    same_example = report(PAIR, (9, 9), (3, 3), (1, 0, 0), (8, 0))
    check("$a --between-nith base base", same_example, summary=True)
    changed_provider = report(PAIR, (9, 9), (3, 3), (1, 0, 0), (8, 0), "sudo-rs")
    check("$a --between-nith base sudo", changed_provider, 1, summary=True)
    c.snapshot("provider")

    check("m=/home/demo/audit-fired")
    check("test -x /bin/busybox && test -w /home/demo")
    check("test ! -e $m")
    check("e='busybox sed'")
    check("$e 's@/bin/id@/bin/busybox@' base >next")
    check(r'''$e -i "s@\"-u\"@\"touch\", \"$m\"@" next''')
    # The two changed paths gain or lose one authentication each. Their
    # other three vectors switch between unlisted command and wrong arguments.
    changed_rules = report(PAIR, (9, 9), (4, 4), (0, 1, 1), (8, 6))
    check("$a --between-nith base next", changed_rules, 1, summary=True)
    c.snapshot("rule-changes")

    check("""$e 's@/bin/sh"@&, "private-arg"@' base >deny""")
    # Moving the explicit denial changes two reasons, with authentication intact.
    changed_reasons = report(PAIR, (9, 9), (3, 4), (1, 0, 0), (9, 2))
    check("$a --between-nith base deny", changed_reasons, 1, summary=True)

    check("echo 'private-arg {' >bad")
    check("busybox ln -s base link")
    for args, error in (
        ("--compare base", "deny: unknown policy version"),
        ("--between-nith base bad", "deny: invalid Nith entry"),
        ("--between-nith base link", "deny: unavailable or unsafe input file"),
        ("--between-nith base next -- /bin/sh", INVALID_REQUEST),
    ):
        check(f"$a {args} >out", error, 2, summary=True)
        check("test ! -s out")
    c.snapshot("rejected")

    check("$a --between-nith base next", changed_rules, 1, summary=True)
    check("$a --compare --nith $s", same_nith, summary=True)
    check("test ! -e $m")
    check("id -u", "1000")
    c.snapshot("after-error")

    if os.environ.get("NIXITH_SYSTEM_R15") == "1":
        check("d='doas-rs audit-self --changes'")
        check("$d --compare $p", changed_requests(installed, 0), summary=True)
        # The replacement stays first in the canonical plan's path order.
        check("$e 's@/bin/id@/bin/hi@' $p >plan")
        changed_plan = report(INSTALLED, (16, 16), (5, 4), (1, 1, 1), (11, 6))
        check("$a --compare plan", changed_plan, 1, summary=True)
        check("$d --compare plan", changed_requests(
            changed_plan, 6,
            'command -> authenticate  ["/bin/hi", "-u"]',
            'authenticate -> command  ["/bin/id", "-u"]',
        ), 1)
        check("$d --compare --nith $s", changed_requests(same_nith, 0), summary=True)
        check("$d --between-nith base base", changed_requests(same_example, 0), summary=True)
        check("$d --between-nith base sudo", changed_requests(changed_provider, 0), 1, summary=True)
        check("$d --compare --nith base",
              changed_requests(smaller, 3, 'authenticate -> command  ["/bin/uname", "-r"]'), 1)
        check("$d --between-nith base next", changed_requests(
            changed_rules, 6,
            'command -> authenticate  ["/bin/busybox", "touch", "/home/demo/audit-fired"]',
            'authenticate -> command  ["/bin/id", "-u"]',
        ), 1)
        c.snapshot("listed")
        check("$d --between-nith deny base", changed_requests(
            changed_reasons, 0,
            'arguments -> explicit  ["/bin/sh"]',
            'explicit -> arguments  ["/bin/sh", "private-arg"]',
        ), 1)
        c.snapshot("denials")

        for args, error in (
            ("", INVALID_REQUEST),
            ("--compare base", "deny: unknown policy version"),
            ("--between-nith base bad", "deny: invalid Nith entry"),
            ("--between-nith base link", "deny: unavailable or unsafe input file"),
            ("--between-nith base next -- /bin/sh", INVALID_REQUEST),
        ):
            command_line = f"$d {args}".rstrip()
            check(f"{command_line} >out", error, 2, summary=True)
            check("test ! -s out")
        check("test ! -e $m")
        check("id -u", "1000")

    maximum(c, lambda cmd: command(c, cmd).removesuffix(PROMPT).rstrip())
    print("PASS installed audit comparison, statuses 0/1/2, private reports and no command execution",
          flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        with machine.guest(desktop=True) as c:
            installed_prompt(c, args, first=True)
            inspect(c)


if __name__ == "__main__":
    entry(__doc__, run)
