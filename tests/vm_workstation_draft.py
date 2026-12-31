#!/usr/bin/env python3
"""Exercise the documented package-only change with no service edits."""
from contextlib import ExitStack

from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_personal import setup
from vm_workstation_stage import PROMPT, worker
from vm_workstation_tools import NOTICE, saved


def inspect(c, boot, check):
    before = worker(check)
    if boot == 1:
        check("busybox ln profile.nith linked")
        reason = check("nixith system packages --stage /etc/nixith/system/next.nith 2>&1 >/dev/null", None)
        require(reason == "nixith: expected a single regular profile.nith", "wrong diagnostic for a linked user file")
        check("busybox rm linked")
        c.line(r"printf '\033[H\033[2J'")
        check("uname -r", "7.4.0")
        check("cat /proc/1/comm", "ninit")
        check("id -u", "1000")
        check("nixith system save --installed mine", saved("mine"))
        check("busybox sed 's/fd, jq/tree/' mine/next.nith >mine/tree.nith")
        check("nixith system diff mine/next.nith mine/tree.nith", "~ personal  fd,jq -> tree\n" + NOTICE)
        plan = check("nixith system packages --draft mine/tree.nith", None).splitlines()
        require(plan[:4] == ["Draft extras  tree", "  + tree", "  - fd", "  - jq"] and
                "+ tree" in plan and plan[-1] == NOTICE, "unexpected combined plan")
        require("+ jq" in check("nixith plan", None).splitlines(), "preview changed draft")
        c.snapshot("draft")
        reply = check("nixith system packages --stage mine/tree.nith", None)
        require("Updated ~/profile.nith only" in reply, "staging failed")
        check("command -v tree || echo 'tree is not active'", "tree is not active")
        active_plan = check("nixith plan", None).splitlines()
        require(active_plan[0] == "+ tree" and len(active_plan) == 2, "staging changed the service graph")
        require("generation 1 verified" in check("nit verify", None), "staging changed the active selection")
        c.snapshot("staged")
        require("Package generation 2" in check("nixith apply", None), "no new package generation")
        require(worker(check) == before, "identical personal service restarted")
    require("generation 2 verified" in check("nit verify", None), "package verification failed")
    require("tree " in check("tree --version", None), "missing tree command")
    check("cat /run/nixith-settings/personal", "fd,jq")
    check("doas-rs check", "valid simulation: doas-rs (3 rules)")
    if boot == 1:
        c.snapshot("active")
        print("PASS documented first-login draft, explicit activation, original worker PID", flush=True)
    else:
        require("Package generation 1" in check("nixith rollback", None), "rollback failed")
        check("command -v tree || echo 'tree is not active'", "tree is not active")
        require("generation 1 verified" in check("nit verify", None), "wrong rolled back generation")
        require("+ tree" in check("nixith plan", None).splitlines(), "rollback lost draft")
        require(worker(check) == before, "unchanged worker restarted on rollback")
        c.snapshot("rollback")
        print("PASS cold boot, package-only rollback and retained tree draft", flush=True)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in (1, 2):
            with machine.guest(desktop=True) as c:
                if boot == 1:
                    c.wait("Type view, apply or Enter to keep a draft", timeout=120 if args.tcg else 55)
                    c.line("")
                    c.wait("Draft kept.")
                c.wait(PROMPT + " nixith>", timeout=120 if args.tcg else 50)

                def check(cmd, expected=""):
                    text = command(c, cmd).removesuffix(PROMPT).rstrip()
                    if expected is not None:
                        require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")
                    return text

                inspect(c, boot, check)


if __name__ == "__main__":
    entry(__doc__, run)
