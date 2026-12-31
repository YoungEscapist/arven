#!/usr/bin/env python3
"""Exercise the Access Lab r9 archive's offline Nith review CLI."""
import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile


SYSTEM_R7 = Path(__file__).resolve().parents[1] / "configs/console/next-personal.nith"
HEADER = "Access Lab  /  simulation only  /  UID 1000  /  system.access (imports ignored)"
DOAS = "doas-rs  authenticate 2  deny 1"
SUDO = "sudo-rs  authenticate 2  deny 1"
DOAS_MATCH = "doas-rs  authenticate  exact rule, authentication required"
SUDO_MATCH = "sudo-rs  authenticate  exact rule, authentication required"
EXPLICIT_DENY = "doas-rs  deny  explicit deny"
ARGS_DIFFER = "doas-rs  deny  arguments differ"
NO_REMOVALS = "removed  authenticate 0  deny 0"
NO_ADDITIONS = "added    authenticate 0  deny 0"
MARKER = "access-review-private-fixture-549"


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def replace_once(data, old, new):
    require(data.count(old) == 1, "unexpected System r7 fixture")
    return data.replace(old, new)


def exercise(archive, work, home, tcg):
    cmd = [sys.executable, "-I", archive]
    env = dict(os.environ, HOME=str(home), USER="host-user", LOGNAME="host-user")
    acceleration = ("--tcg",) if tcg else ()

    def run(label, *args, status=0, lines=(), timeout=160):
        with sp.Popen([*cmd, *acceleration, *args], cwd=work, env=env,
                      stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.PIPE,
                      start_new_session=True) as process:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except sp.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                raise AssertionError(f"{label} timed out") from None
        require(process.returncode == status,
                f"{label} exited {process.returncode}, expected {status}")
        if status == 2:
            require(not stdout, f"{label} wrote to stdout")
            require(stderr.strip(), f"{label} lacked a stderr diagnostic")
            require(MARKER.encode() not in stderr, f"{label} disclosed private input")
            require(b"Traceback" not in stderr, f"{label} exposed a Python traceback")
        else:
            report = "\n".join((HEADER, *lines)) + "\n"
            require(stdout == report.encode(), f"{label} produced an unexpected report")
            require(not stderr, f"{label} wrote to stderr")

    def fixture(name, text):
        (work / name).write_text(text, encoding="utf-8")
        return name

    (work / "projects").mkdir()
    (work / "projects/etc").mkdir()
    (work / "etc").mkdir()
    # These are decoys for account resolution, at both the working and entry directories.
    passwd = f"demo:x:9999:9999:{MARKER}:/invalid:/bin/false\n"
    fixture("etc/passwd", passwd)
    fixture("projects/etc/passwd", passwd)
    fixture("projects/workstation.nith", f'system {{ {MARKER} = "\u2603" }}\n')

    source = SYSTEM_R7.read_text(encoding="utf-8")
    base = fixture("projects/system r7.nith", f"# {MARKER}\n" + source)
    ignored = fixture("projects/ignored.nith", replace_once(
        source, 'import "workstation.nith"', 'import "missing.nith"'))
    sudo = fixture("sudo.nith", replace_once(source, "provider = doas-rs", "provider = sudo-rs"))
    off = fixture("off.nith", 'system { hostname = "off" init = ninit access = { provider = none } }\n')
    renamed = fixture("renamed.nith", source.replace('"demo"', '"anna"'))

    id_rule = '["demo", "root", "/bin/id", "-u"]'
    special_args = ["two words", 'a "quote"', f"$(touch canary); * {MARKER}", ""]
    rule_prefix = ["demo", "root", "/bin/id"]
    edge = fixture("edge.nith", replace_once(
        source, id_rule, json.dumps([*rule_prefix, *special_args])))
    without_empty = fixture("without-empty.nith", replace_once(
        source, id_rule, json.dumps([*rule_prefix, *special_args[:-1]])))

    padded = fixture("limit.nith", source + "#" + "x" * (65535 - len(source.encode())))
    rows = ", ".join(f'["demo", "root", "/bin/id", "n{x}"]' for x in range(63))
    full = fixture("full.nith", replace_once(source, id_rule, rows.rsplit(", [", 1)[0]))
    overflow = fixture("overflow.nith", replace_once(source, id_rule, rows))
    def audit(provider, commands, vectors, explicit, auth):
        total = (commands + 1) * (vectors + 1)
        disabled = int(provider == "none")
        unknown = 0 if disabled else vectors + 1
        args = total - explicit - auth - disabled - unknown
        return (f"{provider}  rules {explicit + auth}  commands {commands}  argument vectors {vectors}",
                f"Rust + Rattle  {total} checks  0 differences",
                f"authenticate {auth}  deny {total - auth}",
                f"deny reasons  explicit {explicit}  arguments {args}  unlisted {unknown}  disabled {disabled}")

    repeated = fixture("same.nith", replace_once(source, '"/bin/uname", "-r"', '"/bin/uname", "-u"'))
    colliding = fixture("collide.nith", replace_once(
        source, id_rule, '["demo", "root", "/bin/nx-review-0", "nx-review-0"]'))
    run("audit shared arguments", "--audit", repeated, lines=audit("doas-rs", 3, 2, 1, 2))
    run("audit reserved sample collision", "--audit", colliding, lines=audit("doas-rs", 3, 3, 1, 2))
    run("audit private argument vector", "--audit", edge, lines=audit("doas-rs", 3, 3, 1, 2))
    run("audit renamed", "--audit", renamed, "--login", "anna", lines=audit("doas-rs", 3, 3, 1, 2))
    run("audit provider change", "--audit", sudo, lines=audit("sudo-rs", 3, 3, 1, 2))
    run("audit disabled", "--audit", off, lines=audit("none", 0, 0, 0, 0))
    run("audit 64 different argv", "--audit", full, lines=audit("doas-rs", 3, 64, 1, 63))
    run("audit 65 rules", "--audit", overflow, status=2)

    def paired(before="doas-rs", after="doas-rs", sizes=(16, 16), axes=(4, 4), counts=(2, 0, 0, 14, 0)):
        kept, gained, lost, same, changed = counts
        paths, vectors = axes
        require(sum(counts) == paths * vectors, "wrong expected matrix")
        different = before != after or bool(gained or lost or changed)
        return (f"Simulation only  uid=1000  provider={before} -> {after}",
                f"Rust + Rattle  before={sizes[0]}  after={sizes[1]}  engine-mismatches=0",
                f"Joint cases={paths * vectors}  paths={paths}  vectors={vectors}  (including unlisted)",
                f"authenticate  kept={kept}  gained={gained}  lost={lost}",
                f"deny  same={same}  reason-changed={changed}",
                f"policy-changed={str(different).lower()}")

    run("audit diff ignores imports", "--audit-diff", base, ignored, lines=paired())
    run("audit diff provider only", "--audit-diff", base, sudo, status=1, lines=paired(after="sudo-rs"))
    run("audit diff disabled", "--audit-diff", base, off, status=1,
        lines=paired(after="none", sizes=(16, 1), counts=(0, 0, 2, 0, 14)))
    run("audit diff renamed", "--audit-diff", renamed, renamed, "--login", "anna", lines=paired())
    run("audit diff wrong login", "--audit-diff", base, renamed, "--login", "anna", status=2)
    run("audit diff distinct empty argument", "--audit-diff", edge, without_empty, status=1,
        lines=paired(axes=(4, 5), counts=(1, 1, 1, 17, 0)))
    run("audit diff shared argument", "--audit-diff", base, repeated, status=1,
        lines=paired(sizes=(16, 12), counts=(1, 1, 1, 13, 0)))
    run("audit diff overflow", "--audit-diff", base, overflow, status=2)
    def exact(label, left, right, words, old, new, *flags):
        run(label, "--audit-compare", left, right, *flags, "--", *words, status=int(old != new),
            lines=("Rust + Rattle  both policies checked  exact request",
                   "before  " + old, "after   " + new))

    unchanged = "doas-rs  deny  command not listed for subject"
    disabled = "none  deny  provider disabled"
    no_args = fixture("no-args.nith", replace_once(source, id_rule, json.dumps(rule_prefix)))
    empty_arg = fixture("empty-arg.nith", replace_once(source, id_rule, json.dumps([*rule_prefix, ""])))
    exact("audited exact provider only", base, sudo, ("/bin/id", "-u"), DOAS_MATCH, SUDO_MATCH)
    exact("audited exact same", base, ignored, ("/bin/id", "-u"), DOAS_MATCH, DOAS_MATCH)
    exact("audited exact explicit to disabled", base, off, ("/bin/sh",), EXPLICIT_DENY, disabled)
    exact("audited exact disabled", off, off, ("/bin/id", "-u"), disabled, disabled)
    exact("audited exact unknown", base, full, ("/bin/missing", MARKER), unchanged, unchanged)
    exact("audited exact empty argument", no_args, empty_arg, ("/bin/id", ""), ARGS_DIFFER, DOAS_MATCH)
    exact("audited exact no argument", no_args, empty_arg, ("/bin/id",), DOAS_MATCH, ARGS_DIFFER)
    exact("audited exact private bytes", edge, without_empty, ("/bin/id", *special_args), DOAS_MATCH, ARGS_DIFFER)
    exact("audited exact renamed", renamed, renamed, ("/bin/id", "-u"), DOAS_MATCH, DOAS_MATCH, "--login", "anna")
    exact("audited exact 64 rules", base, full, ("/bin/id", "n61"), ARGS_DIFFER, DOAS_MATCH)
    run("audited exact bad second", "--audit-compare", base, overflow, "--", "/bin/id", "-u", status=2)
    run("audited exact wrong login", "--audit-compare", base, renamed, "--", "/bin/id", "-u", status=2)
    require(not (work / "canary").exists(), "interpreted a simulated argument")
    print("PASS 12 independent comparisons of one exact request", flush=True)

    run("audit wrong login", "--audit", base, "--login", "anna", status=2)
    run("64 KiB entry", "--review", padded, lines=(DOAS,))
    run("64 rules", "--review", full, lines=("doas-rs  authenticate 63  deny 1",))
    run("65 rules", "--review", overflow, status=2)
    run("unknown command", "--review", base, "--", "/bin/other", "--help", MARKER, status=1,
        lines=("doas-rs  deny  command not listed for subject",))
    run("System r7 summary", "--review", base, lines=(DOAS,))
    run("exact argv", "--review", edge, "--", "/bin/id", *special_args, lines=(DOAS_MATCH,))
    run("explicit deny", "--review", base, "--", "/bin/sh", status=1, lines=(EXPLICIT_DENY,))
    run("disabled provider", "--review", work / off, "--", "/bin/sh", status=1,
        lines=("none  deny  provider disabled",))
    run("replacement login", "--review", renamed, "--login", "anna", "--", "/bin/id", "-u",
        lines=(DOAS_MATCH,))

    run("unchanged comparison with ignored imports", "--compare", base, ignored,
        lines=(f"before  {DOAS}", f"after   {DOAS}", NO_REMOVALS, NO_ADDITIONS))
    run("provider-only summary change", "--compare", base, sudo, status=1,
        lines=(f"before  {DOAS}", f"after   {SUDO}", NO_REMOVALS, NO_ADDITIONS))
    run("added and removed rule counts", "--compare", base, edge, status=1,
        lines=(f"before  {DOAS}", f"after   {DOAS}",
               "removed  authenticate 1  deny 0", "added    authenticate 1  deny 0"))
    run("removed empty argument", "--compare", edge, without_empty, "--", "/bin/id", *special_args,
        status=1, lines=(f"before  {DOAS_MATCH}", f"after   {ARGS_DIFFER}"))
    run("unchanged deny despite unrelated policy changes", "--compare", base, edge, "--",
        "/bin/sh", lines=(f"before  {EXPLICIT_DENY}", f"after   {EXPLICIT_DENY}"))
    run("provider-only request change", "--compare", base, sudo, "--", "/bin/id", "-u",
        status=1, lines=(f"before  {DOAS_MATCH}", f"after   {SUDO_MATCH}"))
    require(not (work / "canary").exists(), "argv metacharacters created a host file")

    duplicate = fixture("duplicate.nith", replace_once(source, id_rule, f"{id_rule}, {id_rule}"))
    typo = fixture("typo.nith", replace_once(source, "permit =", f"permti_{MARKER} ="))
    run("old login unavailable", "--compare", renamed, base, "--login", "anna",
        "--", "/bin/id", MARKER, status=2)
    run("duplicate rule", "--review", duplicate, "--", "/bin/id", MARKER, status=2)
    run("audit duplicate", "--audit", duplicate, status=2)
    run("misspelled access key", "--review", typo, "--", "/bin/id", MARKER, status=2)

    fixture("empty.nith", "")
    fixture("oversize.nith", "#" + MARKER + "x" * 65536)
    os.mkfifo(work / "fifo.nith")
    (work / "link.nith").symlink_to(base)
    for name in ("empty.nith", "oversize.nith", "fifo.nith", "link.nith", "projects", "missing.nith"):
        run(f"unreadable entry {name}", "--review", name, status=2, timeout=15)
    run("unreadable second entry", "--compare", base, "link.nith", status=2, timeout=15)
    for flag, values in (
        ("--provider", ("doas-rs",)),
        ("--project", (base,)),
        ("--plan", ()),
        ("--example", ()),
        ("--source", ()),
        ("--passwd", ("projects/etc/passwd",)),
    ):
        for mode, paths in (("--review", (base,)), ("--compare", (base, sudo)), ("--audit", (base,)),
                            ("--audit-diff", (base, sudo)), ("--audit-compare", (base, sudo))):
            run(f"{mode} rejects {flag}", mode, *paths, flag, *values, status=2, timeout=15)
    for label, args in (
        ("missing entry", ("--review",)),
        ("missing audit entry", ("--audit",)),
        ("missing audited request", ("--audit-compare", base, sudo)),
        ("empty audited request", ("--audit-compare", base, sudo, "--")),
        ("relative audited request", ("--audit-compare", base, sudo, "--", "id", MARKER)),
        ("missing second policy", ("--audit-compare", base, "--", "/bin/id")),
        ("repeated audited request", ("--audit-compare", base, sudo, "--audit-compare", base, off, "--", "/bin/id")),
        ("conflicting audit mode", ("--audit-compare", base, sudo, "--audit-diff", base, off, "--", "/bin/id")),
        ("audited request link", ("--audit-compare", base, "link.nith", "--", "/bin/id")),
        ("audited request fifo", ("--audit-compare", "fifo.nith", sudo, "--", "/bin/id")),
        ("audited request login", ("--audit-compare", base, sudo, "--login", "root", "--", "/bin/id")),
        ("missing audit diff entry", ("--audit-diff", base)),
        ("duplicate audit diff", ("--audit-diff", base, sudo, "--audit-diff", base, off)),
        ("audit diff command", ("--audit-diff", base, sudo, "--", "/bin/id", MARKER)),
        ("audit diff separator", ("--audit-diff", base, sudo, "--")),
        ("audit diff link", ("--audit-diff", base, "link.nith")),
        ("audit diff fifo", ("--audit-diff", "fifo.nith", sudo)),
        ("audit diff login", ("--audit-diff", base, sudo, "--login", "root")),
        ("audit command", ("--audit", base, "--", "/bin/id", MARKER)),
        ("audit separator", ("--audit", base, "--")),
        ("repeated audit", ("--audit", base, "--audit", sudo)),
        ("audit compare", ("--audit", base, "--compare", base, sudo)),
        ("audit review", ("--audit", base, "--review", base)),
        ("audit link", ("--audit", "link.nith")),
        ("missing second entry", ("--compare", base)),
        ("two modes", ("--review", base, "--compare", base, sudo)),
        ("repeated review", ("--review", base, "--review", sudo)),
        ("repeated comparison", ("--compare", base, sudo, "--compare", sudo, base)),
        ("login alone", ("--login", "anna")),
        ("orphan request", ("--", "/bin/id", MARKER)),
        ("check login", ("--check", "--login", "anna")),
        ("project request", ("--project", base, "--", "/bin/id", MARKER)),
        ("duplicate login", ("--review", base, "--login", "demo", "--login", "anna")),
        ("invalid login", ("--review", base, "--login", f"{MARKER}/anna")),
        ("reserved login", ("--review", base, "--login", "root")),
        ("missing command", ("--review", base, "--")),
        ("relative command", ("--compare", base, sudo, "--", MARKER)),
        ("missing separator", ("--review", base, "/bin/id", MARKER)),
        ("too many arguments", ("--review", base, "--", "/bin/id", *([MARKER] * 17))),
        ("oversized argument", ("--review", base, "--", "/bin/id", MARKER + "é" * 129)),
        ("control character in argument", ("--review", base, "--", "/bin/id", MARKER + "\n")),
    ):
        run(label, *args, status=2, timeout=15)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--tcg", action="store_true")
    args = parser.parse_args()
    try:
        require(os.getuid() and os.geteuid(), "run as an ordinary user")
        archive = args.archive.resolve(strict=True)
        require(archive.is_file(), "archive must be a regular file")
        with tempfile.TemporaryDirectory(prefix="access-review-cli-") as directory:
            work = Path(directory) / "work"
            home = Path(directory) / "home"
            work.mkdir()
            home.mkdir()
            exercise(archive, work, home, args.tcg)
    except AssertionError as error:
        parser.exit(1, f"access review CLI: {error}\n")
    except OSError:
        parser.exit(1, "access review CLI: could not read or write a test file or start the archive\n")
    print("Access Lab Nith review CLI passed")


if __name__ == "__main__":
    main()
