#!/usr/bin/env python3
"""Check installed audit-self comparisons on disposable System media."""
from contextlib import ExitStack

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


def maximum(c, invoke):
    """Generate two full, disjoint grids using the signed-in account."""
    def expect(cmd, wanted=""):
        result = invoke(cmd + "; echo $?")
        value = wanted + "\n1" if wanted else "0"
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
    expect("$pair left right", wanted)
    c.snapshot("maximum")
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
