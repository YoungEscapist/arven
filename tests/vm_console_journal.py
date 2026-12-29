#!/usr/bin/env python3
"""Restart the installed system between the package, service and joint journal commits."""
import argparse
import os
from pathlib import Path
import secrets
import shutil
import subprocess as sp
import sys
import tempfile

from vm_console_tty import ROOT, launcher, install, login, require, verify_archive, clean
from vm_console_transfer import ARCHIVE, SNAPSHOT, command, environment, reboot


def interrupt(c, point, action):
    # The demo plan stops boot, activates the new graph, then starts
    # report and boot. Interrupt both writers immediately after activation.
    inner = "NITH_INTERRUPT=after:2 " if point == "nith" else ""
    reply = c.command(f"{inner}NIXITH_INTERRUPT={point} /bin/nixith {action}; echo status=$?".encode())
    require(reply.endswith(b"status=86"), f"missed {action} {point}: {reply[-280:]!r}")
    require(b"pending change" in c.command(b"nixith status"), "missing journal")
    require(b"pending change" in c.command(b"nixith add fd"), "other writes accepted during change")
    if point == "nith":
        state = b"/run/user/1000/ninit-demo"
        require(c.command(b"test -f " + state + b"/transaction && busybox readlink " + state + b"/current")
                == b"generations/3", "interrupted outside pending generation 3")
        require(c.command(b"cat report.log") == b"42\n42\n42", "report started before interruption")
    c.command(b"busybox sync")


def stable(c, packages, services):
    state = c.command(b"nixith status")
    expected = f"Package generation {packages}  Service generation {services}".encode()
    require(expected in state and b"pending change" not in state, f"unexpected status {state[:240]!r}")
    require(c.command(b"nixith recover") == b"no pending change", "pending change on second recovery")
    require(f"generation {packages} verified".encode() in c.command(b"nit verify"), "unverified package set")
    active = services != 1
    require((b"report" in state) == active, "wrong service graph")
    require((b"jq" in state.split()) == active, f"wrong package status: {state[:240]!r}")
    names = [row.split()[0] for row in c.command(b"nit list").splitlines()]
    require(names == ([b"hello", b"jq", b"ripgrep"] if active else [b"hello", b"ripgrep"]),
            f"unexpected package selection {names!r}")
    require(c.command(b"cat note") == b"before-interrupt", "lost unrelated home file")
    require(b"worker\tup\t" in c.command(b"nixith ps worker"), "supervised worker missing")
    plan = c.command(b"nixith plan demo && echo plan-ok")
    require(plan.endswith(b"plan-ok"), f"plan after interruption failed: {plan!r}")
    require(c.command(b"busybox find /tmp -name '.nixith-draft-*' -print") == b"", "work directory survived boot")
    require(c.command(b"busybox find /run/user/1000/nixith -name '*draft-*' -print") == b"",
            "interrupted draft leaked onto persistent storage")


def damaged(c):
    # The demo service appends to a home file at each start. On an uncertain
    # selection even one extra line would be an irreversible side effect.
    path = b"/run/user/1000/nixith/journal"
    require(not c.command(b"mv " + path + b" saved-journal"), "could not preserve valid journal")
    before = c.command(b"cat report.log")
    for mode in ("missing", "malformed"):
        if mode == "malformed":
            require(not c.command(b"echo broken >" + path), "could not stage broken journal")
        reboot(c)
        previous = len(c.output)
        login(c, False)
        require(b"Profile needs attention" in clean(c.output[previous:]), "no recovery notice")
        require(b"State: stopped" in c.command(b"ninitctl --user demo status boot"),
                "boot started with uncertain profile")
        require(b"State: stopped" in c.command(b"ninitctl --user demo status worker"),
                "worker started with uncertain profile")
        require(c.command(b"cat report.log") == before, "saved service ran despite invalid journal")
        require(c.command(b"cat note") == b"before-interrupt", "home unavailable in recovery")
        require(c.command(b"nixith recover; echo status=$?").endswith(b"status=1"), "unsafe recovery")
        if mode == "malformed":
            require(c.command(b"cat " + path) == b"broken", "malformed journal overwritten")
        print(f"PASS {mode} journal, saved services stopped, shell available", flush=True)
    require(not c.command(b"mv saved-journal " + path), "could not restore original journal")
    require(c.command(b"nixith recover") == b"no pending change", "repaired state not accepted")
    c.command(b"ninitctl --user demo start boot")
    require(c.command(b"cat report.log") == before + b"\n42", "could not resume the confirmed graph")


def exercise(archive, qemu):
    verify_archive(archive)
    with tempfile.TemporaryDirectory(prefix="nx-journal-", dir="/dev/shm") as folder:
        work = Path(folder)
        shutil.copyfile(archive, work / ARCHIVE)
        verify_archive(work / ARCHIVE)
        env = environment(work, work / "home", qemu)
        password = secrets.token_hex(16).encode()
        with launcher(command(work), work, env, password) as c:
            install(c, False)
            login(c, False)
            require(not c.command(b"echo before-interrupt >note"), "writing note")
            interrupt(c, "begin", "apply demo")
        require((work / SNAPSHOT).is_file(), "missing snapshot")
        stages = (
            ("apply demo", "begin", 1, 1, 0, b"restored previous selections"),
            ("apply demo", "packages", 1, 1, 0, b"restored previous selections"),
            ("apply demo", "services", 3, 2, 2, b"finished committed change"),
            ("rollback", "packages", 3, 2, 3, b"restored previous selections"),
            ("rollback", "services", 1, 1, 3, b"finished committed change"),
            ("apply demo", "nith", 1, 1, 3, b"restored previous selections"),
        )
        for index, (action, point, packages, graph, lines, result) in enumerate(stages):
            with launcher(command(work), work, env, password) as c:
                login(c, False)
                output = clean(c.output)
                require(result in output and b"Profile needs attention" not in output,
                        f"failed boot recovery after {action} {point}: {output[-470:]!r}")
                stable(c, packages, graph)
                report = c.command(b"test ! -f report.log || cat report.log")
                require(report == b"\n".join([b"42"] * lines),
                        f"unexpected report after {action} {point}: {report!r}")
                print(f"PASS cold start after {action} {point}, packages {packages}, services {graph}, "
                      f"report {report!r}", flush=True)
                if index + 1 < len(stages):
                    action, point, *_ = stages[index + 1]
                    interrupt(c, point, action)
                else:
                    require(b"Service generation" in c.command(b"nixith apply demo"), "fresh apply failed")
                    reboot(c)
                    login(c, False)
                    require(b"pending" not in c.command(b"nixith status"), "new change not committed")
                    damaged(c)
                    require(b"Service generation 1" in c.command(b"nixith rollback"), "fresh rollback failed")
                    stable(c, 1, 1)
        print("PASS automatic joint recovery on the installed disk and subsequent apply, reboot and rollback")


def build(dest):
    nith = dest / "nith"
    tree = Path(os.environ.get("NINIT_TREE", ROOT.parent / "ninit-next"))
    sp.run([os.environ.get("RUSTC", "rustc"), "--edition=2021", "-O", "-C", "strip=symbols", "-Dwarnings",
            "--cfg", "test_interrupts", "--crate-name", "nith", tree / "src/main.rs", "-o", nith],
           timeout=100, check=True)
    binary = dest / "nixith"
    image = dest / "media"
    artifact = dest / "interrupt.pyz"
    sp.run([os.environ.get("RUSTC", "rustc"), "--edition=2021", "-O", "-C", "strip=symbols", "-Dwarnings",
            "--cfg", "user_profile", "--cfg", "installed", "--cfg", "test_interrupts", "--crate-name", "nixith",
            ROOT / "system/main.rs", "-o", binary], timeout=100, check=True)
    sp.run([sys.executable, ROOT / "tools/console_install.py", image, "--serial", "--client", binary, "--nith", nith],
           timeout=240, check=True)
    sp.run([sys.executable, ROOT / "tools/make_console_portable.py", artifact, "--serial", "--media", image],
           timeout=120, check=True)
    return artifact


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--archive", type=Path, help="already built temporary test-only installer")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    if not qemu:
        parser.error("set QEMU to qemu-system-x86_64")
    if args.archive:
        exercise(args.archive, Path(qemu).absolute())
    else:
        directory = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
        with tempfile.TemporaryDirectory(prefix="test-journal-", dir=directory) as folder:
            exercise(build(Path(folder)), Path(qemu).absolute())
