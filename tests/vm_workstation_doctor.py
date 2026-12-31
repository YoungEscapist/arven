#!/usr/bin/env python3
"""Exercise private, read-only diagnostics in an installed encrypted Workstation."""
from contextlib import ExitStack
import os
import re

from vm_console_install import command, entry, require
from vm_workstation import Workstation, installed_prompt
from vm_workstation_personal import setup
from vm_workstation_tools import SYSTEM_R17, SYSTEM_R18


def exercises(c, first):
    links = f"uutils links  {90 if SYSTEM_R17 else 84}"

    def shell(cmd):
        return command(c, cmd).removesuffix("demo@nixith-next").rstrip()

    def silent(cmd):
        result = shell(cmd)
        require(not result, f"unexpected output for {cmd!r}: {result!r}")

    def check(cmd, expected, code=0):
        report = shell(cmd + "; echo $?")
        require(report.endswith("\n" + str(code)), f"wrong status for {cmd}: {report!r}")
        require(expected in report and ("[!!]" in report) == bool(code), f"wrong result: {report!r}")
        require(all(item not in report for item in (
            "demo", "nixith-next", "/bin/", "10.0.", "PRIVATE", "profile-secret",
            "nx-state", "CRYPT-", "0000-0000", "127.0.", "192.168.",
        )), "personal data in report")
        return report

    silent("d='nixith system doctor'")
    silent("r=/run/user/1000/nixith")
    silent("j=$r/journal")
    silent("before=$(busybox sha256sum profile.nith)")
    if first:
        silent("test ! -e $j || echo unexpected")
        c.line("clear")
        baseline = check("nixith system doctor", "Journal matches selections  nit 1  ninit 1")
        require(all(line in baseline for line in (
            "Linux 7.4.0", "PID 1 is ninit", "NoNewPrivs is on", "/state on a LUKS2 mapping",
            "network=dhcp  utilities=uutils  shell=brush" if SYSTEM_R18 else "network=dhcp  shell=uutils",
            links, "Rust + Rattle agree",
            "Nonempty profile.nith", "For package contents run nit verify.",
        )), "missing diagnostic")
        require(baseline.count("[ok]") == 10, "missing successful checks")
        c.snapshot("doctor")
        c.line("clear")
        russian = check("nixith system doctor --ru", "Linux 7.4.0")
        require(russian.count("[ok]") == 10 and "System check" not in russian, "wrong local report")
        c.snapshot("doctor-ru")
        print("PASS private English and Russian diagnostics, UID 1000 on LUKS2", flush=True)
        silent("mkdir fake")
        silent("echo 'echo PRIVATE >called' >fake/doas-rs")
        silent("chmod +x fake/doas-rs")
        silent("cp fake/doas-rs fake/nith")
        require(check("USER=PRIVATE PATH=$PWD/fake:/bin $d", links) == baseline,
                "environment affected diagnostics")
        silent("test ! -e called || echo helper")
        silent("test ! -e $j || echo journal")
        silent("echo PRIVATE >$j")
        check("$d", "Cannot read profile state", 1)
        silent("grep -qx PRIVATE $j && rm $j || echo changed")
        silent("busybox mkfifo $j")
        check("$d", "Cannot read profile state", 1)
        silent("test -p $j && rm $j || echo changed")
        silent("ln -s profile-secret $j")
        check("$d", "Cannot read profile state", 1)
        silent("test -L $j && rm $j || echo changed")
        silent("echo 'nixith-change-1 2 1 1 1 0 0' >$j")
        check("$d", "Selections conflict with journal", 1)
        silent("rm $j")
        silent("echo 'nixith-change-1 1 1 1 1 1 1' >$j")
        silent("printf ab >>$j")
        silent("saved=$(busybox sha256sum $j)")
        c.line("clear")
        check("nixith system doctor", "Interrupted change", 1)
        c.snapshot("interrupted")
        silent('test "$saved" = "$(busybox sha256sum $j)" || echo changed')
        silent("rm $j")
        silent("mv profile.nith backup")
        silent("ln -s backup profile.nith")
        check("$d", "Expected Nonempty profile.nith", 1)
        silent("rm profile.nith && mv backup profile.nith")
        require(check("$d", links) == baseline, "state changed after failures")
        print("PASS PATH isolation, malformed, FIFO, indirect, divergent and pending journal, indirect draft", flush=True)
        require("Package generation 2" in shell("nixith apply"), "first activation failed")
    active = check("$d", "Journal matches selections  nit 2  ninit")
    require(re.search(r"nit 2  ninit [1-9][0-9]*\n", active), "unexpected active pair")
    require("generation 2 verified" in shell("nit verify"), "active packages invalid")
    if first:
        c.snapshot("active")
    else:
        require("Package generation 1" in shell("nixith rollback"), "rollback failed")
        check("$d", "Journal matches selections  nit 1  ninit 1")
        require("generation 1 verified" in shell("nit verify"), "restored packages invalid")
        c.snapshot("restored")
    silent('test "$before" = "$(busybox sha256sum profile.nith)" || echo changed')
    print("PASS generation and package verification", "after apply" if first else "after reboot and rollback", flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        fallback = os.environ.get("NIXITH_DOCTOR_POLICY")
        if fallback:
            expected = {"plain": "doas-rs rules valid  (build without Rattle audit)",
                        "none": "Access simulator disabled in project"}[fallback]
            with machine.guest(desktop=True) as c:
                installed_prompt(c, args, first=True)
                c.line("clear")
                health = command(c, "nixith system doctor; echo $?").removesuffix("demo@nixith-next").rstrip()
                require(health.endswith("\n0") and health.count("[ok]") == 10
                        and expected in health and "Rust + Rattle" not in health,
                        f"wrong {fallback} diagnostic: {health!r}")
                c.snapshot("capabilities")
                print("PASS optional policy mode", fallback, flush=True)
            return
        for first in (True, False):
            with machine.guest(desktop=True) as c:
                installed_prompt(c, args, first)
                exercises(c, first)


if __name__ == "__main__":
    entry(__doc__, run)
