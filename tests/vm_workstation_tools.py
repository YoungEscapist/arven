#!/usr/bin/env python3
"""Verify editable projects, personal recovery and the additional uutils in an installed guest."""
from contextlib import ExitStack
import os

from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_project import setup


SYSTEM_R18 = os.environ.get("NIXITH_SYSTEM_R18") == "1"
SYSTEM_R17 = SYSTEM_R18 or os.environ.get("NIXITH_SYSTEM_R17") == "1"
SYSTEM_R16 = SYSTEM_R17 or os.environ.get("NIXITH_SYSTEM_R16") == "1"
SYSTEM_R15 = SYSTEM_R17 or os.environ.get("NIXITH_SYSTEM_R15") == "1"
SYSTEM_R14 = SYSTEM_R15 or os.environ.get("NIXITH_SYSTEM_R14") == "1"
SYSTEM_R13 = SYSTEM_R14 or os.environ.get("NIXITH_SYSTEM_R13") == "1"
SYSTEM_R10 = SYSTEM_R13 or os.environ.get("NIXITH_SYSTEM_R10") == "1"
SYSTEM_R9 = SYSTEM_R10 or os.environ.get("NIXITH_SYSTEM_R9") == "1"
SYSTEM_R8 = SYSTEM_R9 or os.environ.get("NIXITH_SYSTEM_R8") == "1"
SYSTEM_R7 = SYSTEM_R8 or os.environ.get("NIXITH_SYSTEM_R7") == "1"
SYSTEM_R6 = SYSTEM_R7 or os.environ.get("NIXITH_SYSTEM_R6") == "1"
SYSTEM_R5 = SYSTEM_R6 or os.environ.get("NIXITH_SYSTEM_R5") == "1"
SYSTEM_R4 = SYSTEM_R5 or os.environ.get("NIXITH_SYSTEM_R4") == "1"
DIRECT_ACCESS = SYSTEM_R4 or os.environ.get("NIXITH_DIRECT_ACCESS") == "1"
UUTILS_COUNT = 90 if SYSTEM_R17 else 84 if SYSTEM_R13 else 79 if SYSTEM_R10 else 74 if SYSTEM_R6 else 69 if SYSTEM_R4 else 64

NOTICE = "Preview only. System and personal profile unchanged."
VANILLA = "No changes to the image configuration.\n" + NOTICE
INSTALLED = "~ language  ru -> en\n" + NOTICE


def saved(label):
    return f"Saved ~/{label}/next.nith\nReview with nixith system plan ~/{label}/next.nith"


def exported(label, selection):
    return (f"Draft extras  {selection}\nPersonal services and other packages are not exported.\n"
            + saved(label))


def audit(origin="Installed plan", provider="doas-rs", rules=3):
    prefix = f"{origin}\nSimulation only  uid=1000  provider={provider}  rules={rules}\n"
    # Each fixture has one distinct path and vector per rule and one denial
    # when enabled. Every in-scope command has one match among rules+1 vectors.
    width = rules + 1
    checks = width * width
    disabled = int(provider == "none")
    explicit = 1 - disabled
    auth = rules - explicit
    unlisted = width if rules else 0
    arguments = rules * (width - 1)
    deny = disabled + explicit + unlisted + arguments
    require(auth + deny == checks, "inconsistent audit fixture")
    return (prefix + f"Rust + Rattle  checks={checks}  differences=0\n"
            f"authenticate={auth}  deny={deny}\n"
            f"explicit={explicit}  arguments={arguments}  unlisted={unlisted}\n"
            f"absent=0  disabled={disabled}")


def inspect_audit(check, login, boot):
    nith = "Nith proposal, system.access only (imports ignored)"
    check("busybox stat -c '%u %a' / /libexec /libexec/nixith /libexec/nixith/access-rattle",
          "0 755\n0 755\n0 755\n0 755")
    check("busybox stat -c '%a' /tmp /dev/shm", "1777\n1777")
    if login == "demo":
        check("doas-rs audit-self", audit())
        check("doas-rs audit-self --nith $src", audit(nith))
        check("doas-rs audit-self /etc/nixith/access.plan", audit("Proposed plan"))
    else:
        check("doas-rs audit-self 2>/dev/null || echo $?", "2")
        check("doas-rs audit-self --nith $src 2>/dev/null || echo $?", "2")
    check("USER=demo doas-rs audit-self --nith direct.nith", audit(nith, rules=2))
    check("doas-rs audit-self --nith sudo.nith", audit(nith, "sudo-rs", 2))
    check("doas-rs audit-self --nith off.nith", audit(nith, "none", 0))
    check("doas-rs audit-self --nith off.nith -- /bin/id 2>/dev/null || echo $?", "2")
    if SYSTEM_R14:
        pair = ("Nith  two proposals, system.access only (imports ignored)\n"
                "Simulation only  uid=1000  provider=doas-rs -> sudo-rs\n"
                "Rust + Rattle  before=9  after=9  engine-mismatches=0\n"
                "Joint cases=9  paths=3  vectors=3  (including unlisted)\n"
                "authenticate  kept=1  gained=0  lost=0\n"
                "deny  same=8  reason-changed=0\npolicy-changed=true\n1")
        check("p='doas-rs audit-self --between-nith'", "")
        check("USER=demo $p direct.nith sudo.nith; echo $?", pair)
        if login != "demo":
            check("doas-rs audit-self --compare --nith direct.nith 2>/dev/null; echo $?", "2")
            check("$p $src direct.nith 2>/dev/null; echo $?", "2")
        if SYSTEM_R15:
            check("d='doas-rs audit-self --changes'", "")
            check("a='--between-nith direct.nith'", "")
            details = pair.removesuffix("\n1") + "\nChanged requests  listed=0  other-denials=0\n1"
            check("USER=demo $d $a sudo.nith; echo $?", details)
            if login != "demo":
                check("$d --compare --nith direct.nith 2>/dev/null; echo $?", "2")
                check("$d --between-nith $src direct.nith 2>/dev/null; echo $?", "2")
            print(f"PASS boot {boot}, {login} detailed audit stays bound to UID 1000", flush=True)
        print(f"PASS boot {boot}, {login} compared proposals against the current account database", flush=True)
    if boot == 1:
        check("busybox ln -s direct.nith linked-proposal", "")
        check("doas-rs audit-self --nith linked-proposal 2>/dev/null || echo $?", "2")
        check("busybox mkdir fake", "")
        check("echo 'touch unexpected' >fake/access-rattle", "")
        check("busybox chmod 755 fake/access-rattle", "")
        check("PATH=$PWD/fake:/bin doas-rs audit-self --nith direct.nith", audit(nith, rules=2))
        check("test ! -e unexpected && echo ok", "ok")
    print(f"PASS boot {boot}, {login} UID-scoped Rust/Rattle audit, no sudo or execution", flush=True)


def inspect_direct_access(check, login, boot):
    preface = "Nith: system.access only (imports ignored)\n"
    preview = preface + "proposal only: uid=1000 (not applied)\n"
    listing = (preview + 'simulation: doas-rs uid=1000 (no execution)\n'
               'authenticate root ["/bin/id", "-u"]\n'
               'deny root ["/bin/sh"]')
    match = preview + "simulation: doas-rs: exact rule, authentication required (not executed)"
    compare = preface + "simulation: diff-self uid=1000 (no execution)"

    check("src=/etc/nixith/system/next.nith", "")
    if login == "demo":
        check("doas-rs preview-self --nith $src; echo $?",
              listing + '\nauthenticate root ["/bin/uname", "-r"]\n0')
        check("doas-rs preview-self --nith $src -- /bin/id -u; echo $?", match + "\n0")
        check("doas-rs diff-self --nith $src; echo $?", compare + "\n0")

    check("USER=other doas-rs example-self >direct.nith; echo $?", "0")
    check(f"""busybox grep -c '"{login}"' direct.nith""", "2")
    check("doas-rs preview-self --nith direct.nith; echo $?", listing + "\n0")
    check("doas-rs preview-self --nith direct.nith -- /bin/id -u; echo $?", match + "\n0")
    check("doas-rs preview-self --nith direct.nith -- /bin/id -u -g; echo $?",
          preview + "deny: arguments differ\n1")
    check("doas-rs preview-self --nith direct.nith -- /bin/sh; echo $?",
          preview + "deny: explicit deny\n1")
    if login == "demo":
        check("doas-rs diff-self --nith direct.nith; echo $?",
              compare + '\n- authenticate root ["/bin/uname", "-r"]\n1')
    else:
        check("doas-rs preview-self --nith $src 2>direct.err; echo $?", "2")
        check("busybox cat direct.err", "deny: unknown access subject in system passwd")
        check("doas-rs diff-self --nith direct.nith 2>direct.err; echo $?", "2")
        check("busybox cat direct.err", "deny: subject and uid do not match the account database")
    if SYSTEM_R4:
        check("""busybox sed 's/"-u"/"-g"/' direct.nith >new.nith""", "")
        check("d='doas-rs diff-self --between-nith'", "")
        pair = "Nith  two proposals, system.access only (imports ignored)\n"
        single = "simulation: diff-self uid=1000 (one request, no execution)\n"
        check("$d direct.nith new.nith -- /bin/id -u; echo $?", pair + single +
              "before  doas-rs  authenticate  exact rule, authentication required\n"
              "after   doas-rs  deny  arguments differ\n1")
        check("$d direct.nith new.nith -- /bin/sh; echo $?", pair + single +
              "before  doas-rs  deny  explicit deny\nafter   doas-rs  deny  explicit deny\n0")
        if SYSTEM_R5:
            if boot == 1:
                check("doas-rs example-self --provider sudo-rs >sudo.nith", "")
                check("doas-rs example-self --provider none >off.nith", "")
            check("$d direct.nith sudo.nith -- /bin/id -u; echo $?", pair + single +
                  "before  doas-rs  authenticate  exact rule, authentication required\n"
                  "after   sudo-rs  authenticate  exact rule, authentication required\n1")
            check("$d sudo.nith off.nith -- /bin/sh; echo $?", pair + single +
                  "before  sudo-rs  deny  explicit deny\nafter   none  deny  provider disabled\n1")
            check("command -v sudo || echo absent", "absent")
            if SYSTEM_R9:
                inspect_audit(check, login, boot)
            print(f"PASS boot {boot}, {login} compared sudo-rs and disabled proposals without sudo", flush=True)
        check("busybox id -u", "1000")
        print(f"PASS boot {boot}, {login} compared two personal Nith entries for one command", flush=True)
    print(f"PASS boot {boot}, {login} checked direct Nith rule previews and comparison", flush=True)


def utilities_shell(c, check, boot):
    check("nixith system plan --installed mine/next.nith",
          "No changes to the installed configuration.\n" + NOTICE)
    check("nixith system plan --installed base/next.nith", "~ language  en -> ru\n" + NOTICE)
    check("nixith system diff mine/next.nith mine/bb.nith", "~ utilities  uutils -> busybox\n" + NOTICE)
    check("nixith system diff mine/bb.nith mine/next.nith", "~ utilities  busybox -> uutils\n" + NOTICE)
    check("nixith system diff mine/next.nith mine/next.nith",
          "No changes between the two projects.\n" + NOTICE)
    if boot == 1:
        c.snapshot("compare")
        check("m=mine/next.nith")
        check("busybox sed 's/ cat, / /' $m >mine/small.nith")
        check("busybox sed 's/ cat, / unknown, /' $m >mine/bad.nith")
        check("echo 'touch unexpected' >env-file")
        check("echo true | ENV=env-file nixith system shell $m")
        check("test ! -e unexpected && echo clean", "clean")
        check("nixith system diff $m mine/bad.nith 2>/dev/null || echo blocked", "blocked")
        check("echo 'touch wrong' | nixith system shell mine/bad.nith 2>/dev/null || echo blocked", "blocked")
        check("test ! -e wrong && echo clean", "clean")
    check("nixith system plan --installed mine/small.nith", "- uutils  cat\n" + NOTICE)
    check("s='nixith system shell mine/small.nith'")
    check("echo 'exit 37' | $s; echo $?", "37")
    check("echo 'test -z \"$ENV\" && id -u' | $s", "1000")
    check("echo 'command -v dir || echo absent' | nixith system shell mine/bb.nith", "absent")
    check("echo 'readlink $(command -v cat)' | $s", "/bin/busybox")
    check("echo 'readlink $(command -v ls)' | $s", "/libexec/uutils/ls")
    if SYSTEM_R10:
        check("echo 'readlink $(command -v uptime)' | $s", "/libexec/uutils/uptime")
        check("b='nixith system shell mine/bb.nith'")
        check("echo 'readlink $(command -v uptime)' | $b", "/bin/busybox")
    if SYSTEM_R13:
        check("echo 'readlink $(command -v stty)' | $s", "/libexec/uutils/stty")
        check("echo 'command -v ptx || echo absent' | $b", "absent")
    check("echo 'command -v cat' | $s >child-path")
    check("test ! -L $(cat child-path) && echo clean", "clean")
    check("command -v cat", "/libexec/uutils/cat")
    if boot == 1:
        c.line("nixith system shell mine/small.nith")
        screen = c.wait("tools>")
        require(f"Temporary shell  /  {UUTILS_COUNT - 1} uutils commands" in screen, "wrong subset")
        c.line("readlink $(command -v cat)")
        c.wait("tools> readlink $(command -v cat)\n/bin/busybox\ntools>")
        c.line("readlink $(command -v ls)")
        c.wait("tools> readlink $(command -v ls)\n/libexec/uutils/ls\ntools>")
        c.line("expr 11 + 12")
        c.wait("tools> expr 11 + 12\n23\ntools>")
        c.snapshot("shell")
        c.line("exit")
        farewell = "exit\n" if SYSTEM_R18 else ""
        c.wait("tools> exit\n" + farewell + "demo@nixith-next nixith>")
    check("command -v cat", "/libexec/uutils/cat")
    check("busybox cmp before profile.nith && echo same", "same")
    print(f"PASS boot {boot}, installed comparison, Nith diff, temporary uutils shell and parent PATH", flush=True)


def inspect(c, check, prompt, boot):
    check("nixith system source", "/etc/nixith/system/next.nith")
    report = command(c, "nixith system").removesuffix(prompt).rstrip()
    for row in ("language ru en", f"uutils {UUTILS_COUNT} commands in image, enabled", "Access doas-rs simulator (3 rules)"):
        require(row in " ".join(report.split()), f"missing {row} in report: {report!r}")
    if boot == 1:
        c.snapshot("settings")
        check("busybox cp profile.nith before")
        check("HOME=/tmp nixith system save base", saved("base"))
        check("nixith system save --installed mine", saved("mine"))
    check("nixith system plan base/next.nith", VANILLA)
    delta = "~ utilities  (wizard) -> uutils\n" if "utilities (wizard) uutils" in " ".join(report.split()) else ""
    check("nixith system plan mine/next.nith", INSTALLED.replace(NOTICE, delta + NOTICE))
    if SYSTEM_R5:
        require("utilities uutils uutils" in " ".join(report.split()), "missing explicit shell choice")
        check("cat /run/nixith-settings/utilities", "uutils")
        check("busybox grep -c 'utilities = uutils' mine/next.nith", "1")
        if boot == 1:
            check("busybox sed 's/utilities = uutils/utilities = busybox/' mine/next.nith >mine/bb.nith")
        check("nixith system plan mine/bb.nith", "~ language  ru -> en\n~ utilities  uutils -> busybox\n" + NOTICE)
        check("command -v dir", "/libexec/uutils/dir")
        if boot == 1:
            c.snapshot("utilities")
        print(f"PASS boot {boot}, saved explicit uutils and previewed BusyBox without applying it", flush=True)
    if boot == 1:
        c.snapshot("saved")
    check("p=/etc/nixith/system")
    check("busybox cmp $p/next.nith base/next.nith && echo ok", "ok")
    for item in ("workstation.nith", "etc/passwd", "etc/group"):
        check(f"busybox cmp $p/{item} mine/{item} && echo ok", "ok")
    check("stat -c %a mine mine/etc mine/next.nith mine/etc/passwd", "700\n700\n600\n600")
    if boot == 1:
        check("nixith system save mine 2>/dev/null || echo exists", "exists")
        check("busybox ln -s missing trap")
        check("nixith system save trap 2>/dev/null || echo kept", "kept")
        check("readlink trap", "missing")
        check("nixith system save ../outside 2>/dev/null || echo blocked", "blocked")
        check("test ! -e /tmp/base && echo ok", "ok")
        check("r=/run/user/1000/nit")
        check("busybox chmod 000 $r")
        try:
            check("nixith status 2>/dev/null || echo unavailable", "unavailable")
            if SYSTEM_R16:
                output = command(c, "nixith system doctor; echo $?").removesuffix(prompt).rstrip()
                require(output.endswith("\n1") and "Cannot read profile state" in output
                        and "Linux 7.4.0" in output and "Rust + Rattle agree" in output,
                        "doctor did not isolate the inaccessible package profile")
                print("PASS boot checks during personal recovery", flush=True)
            if SYSTEM_R7:
                check("nixith system packages mine/next.nith 2>/dev/null || echo unavailable", "unavailable")
            check("nixith system source", "/etc/nixith/system/next.nith")
            check("nixith system save rescue", saved("rescue"))
            check("nixith system plan rescue/next.nith", VANILLA)
        finally:
            check("busybox chmod 700 $r")
        c.snapshot("recovery")
    check("busybox cmp before profile.nith && echo same", "same")
    check("doas-rs check", "valid simulation: doas-rs (3 rules)")
    require("generation 1 verified" in command(c, "nit verify"), "personal package generation changed")
    print(f"PASS boot {boot}, verified base and installed choices, account templates, personal profile and simulation")


def files(c, check, boot):
    if boot == 1:
        for name in ("install", "link", "mkfifo", "truncate", "unlink"):
            check(f"command -v {name}", f"/libexec/uutils/{name}")
        check("install -D -m 0600 mine/next.nith copies/file")
        check("link copies/file copies/hard")
        check("mkfifo -m 0600 copies/pipe")
        check("test -p copies/pipe && echo fifo", "fifo")
        check("truncate -s 64 copies/hard")
        check("stat -c %s copies/file", "64")
        check("unlink copies/hard")
        check("unlink copies/pipe")
        c.snapshot("files")
    check("stat -c %a:%s:%h copies/file", "600:64:1")
    check("test ! -e copies/hard && test ! -e copies/pipe && echo clean", "clean")
    print(f"PASS boot {boot}, uutils install, hard links, FIFO, truncate and unlink")


def listings(c, check, boot):
    if boot == 1:
        for name in ("dir", "dircolors", "pathchk", "pr", "vdir"):
            check(f"command -v {name}", f"/libexec/uutils/{name}")
        check("mkdir 'my list'")
        check("touch 'my list/page 10' 'my list/page 2'")
        check("dir -1vN 'my list' >pages")
    check("pathchk --portability -- pages; echo $?", "0")
    check("dir -1vN 'my list'", "page 2\npage 10")
    check("vdir -1N 'my list'", "page 10\npage 2")
    check("pr -t -n:2 -N 7 pages", " 7:page 2\n 8:page 10")
    check("dircolors -b >/dev/null; echo $?", "0")
    if boot == 1:
        c.snapshot("listing")
    print(f"PASS boot {boot}, directory listing, path checks, colors and numbered text", flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in (1, 2):
            with machine.guest(desktop=True) as c:
                prompt = "demo@nixith-next"
                if SYSTEM_R7 and boot == 1:
                    plan = c.wait("Type view, apply or Enter to keep a draft", timeout=120 if args.tcg else 60)
                    require("+ fd\n+ jq" in plan and "+ tree" not in plan, "unexpected preset")
                    c.line("")
                    c.wait("Draft kept.")
                c.wait(prompt + " nixith>", timeout=90 if args.tcg else 35)

                def check(cmd, expected=""):
                    text = command(c, cmd).removesuffix(prompt).rstrip()
                    require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")

                check("uname -r", "7.4.0")
                check("cat /proc/1/comm", "ninit")
                check("id -u", "1000")
                if SYSTEM_R13:
                    from workstation_terminal_cases import terminal_tools
                    terminal_tools(c, check, boot)
                inspect(c, check, prompt, boot)
                if SYSTEM_R6:
                    utilities_shell(c, check, boot)
                    if boot == 1:
                        from workstation_uutils_calculation import exercise
                        exercise(check, boot)
                        c.snapshot("checks")
                if SYSTEM_R10:
                    from workstation_uutils_process import exercise
                    exercise(check, boot)
                    c.snapshot("process")
                if SYSTEM_R17:
                    from workstation_uutils_r17 import exercise
                    exercise(check, boot)
                if DIRECT_ACCESS:
                    inspect_direct_access(check, "demo", boot)
                    if boot == 1:
                        c.snapshot("rules")
                        if SYSTEM_R5:
                            c.snapshot("providers")
                files(c, check, boot)
                if SYSTEM_R4:
                    listings(c, check, boot)


if __name__ == "__main__":
    entry(__doc__, run)
