#!/usr/bin/env python3
"""Check installed audit-self --request comparisons on disposable System media."""
from contextlib import ExitStack

from vm_console_install import command, entry, require
from vm_workstation import Workstation, installed_prompt
from vm_workstation_compare import INSTALLED, INVALID_REQUEST, NITH, PAIR, PRIVATE, PROMPT
from vm_workstation_personal import setup


def inspect(c):
    def check(cmd, expected="", status=0, *, private=False):
        text = command(c, f"{cmd}; echo $?").removesuffix(PROMPT).rstrip()
        if private:
            require(not any(value in text for value in PRIVATE), f"policy details in {cmd!r}")
        result = f"{expected}\n{status}" if expected else str(status)
        require(text == result, f"{cmd}: {text!r}, expected {result!r}")

    def request(args, before, after, *, scope=PAIR, grids=(9, 9), provider="doas-rs"):
        changed = before != after or provider != "doas-rs"
        expected = (
            f"{scope}\n"
            f"Simulation only  uid=1000  provider=doas-rs -> {provider}\n"
            f"Rust + Rattle  before={grids[0]}  after={grids[1]}  engine-mismatches=0\n"
            f"One request  before={before}  after={after}\n"
            f"request-changed={str(changed).lower()}"
        )
        check(f"$q {args}", expected, int(changed), private=True)

    check("id -u", "1000")
    check("command -v doas-rs", "/bin/doas-rs")
    check("umask 077")
    check('rd=$(busybox mktemp -d "$HOME/request.XXXXXX") && cd "$rd"')
    check("a='doas-rs audit-self'")
    check("q='doas-rs audit-self --request'")
    check("p=/etc/nixith/access.plan")
    check("s=/etc/nixith/system/next.nith")
    check("doas-rs example-self >base")
    check("doas-rs example-self --provider sudo-rs >sudo")
    check("doas-rs example-self --provider none >off")

    auth = "authenticate"
    request("--compare $p -- /bin/id -u", auth, auth, scope=INSTALLED, grids=(16, 16))
    request("--compare --nith $s -- /bin/sh", "explicit", "explicit",
            scope=f"{INSTALLED}\n{NITH}", grids=(16, 16))
    # The missing uname rule changes the full comparison, but not the id request.
    for path, after in (("/bin/id -u", auth), ("/bin/uname -r", "command")):
        request(f"--compare --nith base -- {path}", auth, after,
                scope=f"{INSTALLED}\n{NITH}", grids=(16, 9))
    c.snapshot("request-installed")

    request("--between-nith base sudo -- /bin/id -u", auth, auth, provider="sudo-rs")
    request("--between-nith base off -- /bin/id -u", auth, "disabled",
            grids=(9, 1), provider="none")
    request("--between-nith base base -- /bin/id -u ''", "arguments", "arguments")
    request("--between-nith base base -- /bin/other private-arg", "command", "command")
    c.snapshot("request-provider")

    check("e='busybox sed'")
    check("""$e 's@/bin/sh"@&, "private-arg"@' base >deny""")
    request("--between-nith base deny -- /bin/sh", "explicit", "arguments")
    request("--between-nith base deny -- /bin/sh private-arg", "arguments", "explicit")
    request("--between-nith base deny -- /bin/id -u", auth, auth)
    c.snapshot("request-denials")

    check("test -x /bin/busybox && test -w .")
    check("m=$rd/audit-fired")
    check("test ! -e $m")
    check("$e 's@/bin/id@/bin/busybox@' base >next")
    check(r'''$e -i "s@\"-u\"@\"touch\", \"$m\"@" next''')
    request("--between-nith base next -- /bin/id -u", auth, "command")
    request("--between-nith base next -- /bin/busybox touch $m", "command", auth)
    request("--between-nith next next -- /bin/busybox touch $m", auth, auth)
    check("test ! -e $m")
    c.snapshot("request-simulation")

    check("echo 'private-arg {' >bad")
    check("busybox ln -s base link")
    for args, error in (
        ("--compare $p -- /bin/id -u", INVALID_REQUEST),
        ("--between-nith base next -- /bin/sh", INVALID_REQUEST),
        ("--changes --between-nith base next -- /bin/sh", INVALID_REQUEST),
        ("--request", INVALID_REQUEST),
        ("--request -- /bin/id -u", INVALID_REQUEST),
        ("--request --nith base -- /bin/id -u", INVALID_REQUEST),
        ("--request --compare $p", INVALID_REQUEST),
        ("--request --between-nith base next", INVALID_REQUEST),
        ("--request --between-nith base -- /bin/id", INVALID_REQUEST),
        ("--request --compare $p --", INVALID_REQUEST),
        ("--request --compare $p /bin/id -u", INVALID_REQUEST),
        ("--request --compare --between-nith base next -- /bin/id", INVALID_REQUEST),
        ("--request --changes --compare $p -- /bin/id", INVALID_REQUEST),
        ("--changes --request --compare $p -- /bin/id", INVALID_REQUEST),
        ("--request --compare $p -- id -u", "deny: expected an absolute command path"),
        ("--request --compare base -- /bin/id", "deny: unknown policy version"),
        ("--request --between-nith base bad -- /bin/id", "deny: invalid Nith entry"),
        ("--request --between-nith link base -- /bin/id", "deny: unavailable or unsafe input file"),
    ):
        check(f"$a {args} >out", error, 2, private=True)
        check("test ! -s out")
    c.snapshot("request-rejected")

    # Two disjoint sets of 64 paths and vectors give 65 * 65 checks on each side.
    check("$e '/permit/,$d' base >head")
    check("echo 'permit = [' >>head")
    check("r='s@.*@[\"demo\",\"root\",\"/bin/c&\",\"x&\"],@'")
    check("""seq 64 | $e "$r" | $e '$s/,$//' >rows""")
    check("cat head rows >left; echo '] } }' >>left")
    check("""$e 's@/c@/d@g;s@"x@"y@g' left >right""")
    request("--between-nith left right -- /bin/d64 y64", "command", auth, grids=(4225, 4225))
    c.snapshot("request-maximum")

    check("test ! -e $m")
    check("id -u", "1000")
    check('cd "$HOME"')
    print("PASS private audit-self requests, statuses 0/1/2, full grids and no execution", flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        with machine.guest(desktop=True) as c:
            installed_prompt(c, args, first=True)
            inspect(c)


if __name__ == "__main__":
    entry(__doc__, run)
