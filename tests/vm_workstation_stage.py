#!/usr/bin/env python3
"""Stage changes from a full System project without replacing unrelated user edits."""
from contextlib import ExitStack
import re

from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_personal import setup, preview
from vm_workstation_tools import NOTICE, SYSTEM_R9, exported, saved

PROMPT = "demo@nixith-next"


def worker(check):
    match = re.search(r"worker\s+up\s+([0-9]+)\s+process", check("nixith ps", None))
    require(match and int(match.group(1)) > 1, "personal worker is not running")
    return match.group(1)


def no_export(check):
    if SYSTEM_R9:
        check("nixith system save --draft nope 2>/dev/null || echo refused", "refused")
        check("test ! -e nope && echo clean", "clean")


def staged_export(check, label, selection, template):
    if SYSTEM_R9:
        check(f"nixith system save --draft {label}", exported(label, selection))
        check(f"busybox cmp {template} {label}/next.nith && echo exact", "exact")
        for item in ("workstation.nith", "etc/passwd", "etc/group"):
            check(f"busybox cmp mine/{item} {label}/{item} && echo template", "template")
        check(f"busybox find {label} -type f | busybox wc -l", "4")
        check(f"stat -c %a {label} {label}/etc {label}/next.nith", "700\n700\n600")


def negative(check):
    check("f=profile.nith")
    check("busybox cp $f pristine")
    for expression in ("/personal =/d", "s/fd, jq/fd, fd/", "s/fd, jq/unknown/"):
        check(f"busybox sed '{expression}' $m >mine/bad.nith")
        check("$s mine/bad.nith >/dev/null 2>&1 || echo refused", "refused")
    check("busybox cp $m mine/fake.nith")
    check("echo 'service extra { exec = [\"/bin/false\"] }' >>mine/fake.nith")
    check("$s mine/fake.nith >/dev/null 2>&1 || echo refused", "refused")
    check("busybox cmp $f pristine && echo kept", "kept")
    check("busybox ln $f alias")
    no_export(check)
    reason = check("$s $t 2>&1 >/dev/null || echo refused", None)
    require("expected a single regular profile.nith" in reason and reason.endswith("refused"),
            f"missing personal hardlink rejection: {reason!r}")
    check("busybox cmp $f alias && echo kept", "kept")
    check("busybox rm alias")
    check("busybox mv $f saved && busybox ln -s saved $f")
    no_export(check)
    check("$s $t >/dev/null 2>&1 || echo refused", "refused")
    check("test -L $f && busybox cmp saved pristine && echo kept", "kept")
    check("busybox rm $f && busybox mv saved $f")
    check("echo 'malformed' >>$f")
    check("busybox cp $f broken")
    no_export(check)
    check("$s $t >/dev/null 2>&1 || echo refused", "refused")
    check("busybox cmp broken $f && echo kept", "kept")
    check("busybox cp pristine $f")
    # Reject a draft that would lose a program required by its service.
    check("""busybox sed -i 's|"/bin/busybox", "sleep"| "pkg:jq/jq"|' $f""")
    check("busybox cp $f needed")
    check("nixith plan >/dev/null && echo ready", "ready")
    check("$s $t >/dev/null 2>&1 || echo refused", "refused")
    check("busybox cmp needed $f && echo kept", "kept")
    check("busybox cp pristine $f")
    check("r=/run/user/1000/nit")
    check("busybox chmod 000 $r")
    try:
        no_export(check)
        check("$s $t >/dev/null 2>&1 || echo refused", "refused")
        check("nixith system source", "/etc/nixith/system/next.nith")
    finally:
        check("busybox chmod 700 $r")
    check("busybox cmp pristine $f && echo kept", "kept")
    print("PASS invalid projects, bad drafts, required command, links and unavailable session left intact")


def first(c, check):
    check("nixith system save --installed mine", saved("mine"))
    check("busybox sed 's/fd, jq/tree/' $m >$t")
    check("busybox sed 's/fd, jq//' $m >$e")
    check("busybox sed 's/fd, jq/fd, jq, tree/' $m >$a")
    check("$pkg $t", preview("tree", "+ tree"))
    pid = worker(check)
    negative(check)
    require("Draft updated" in check("nixith add which", None), "cannot queue the unrelated package")
    check("busybox sed -i s/86400/86399/ $f")
    check("echo '# my settings' >>$f")
    check("busybox cp $f personal")
    check("busybox grep -c 86399 $f", "1")
    check("busybox tail -n +2 $f >services")
    plan = check("$pkg --draft $t", None)
    for row in ("Draft extras  tree", "  + tree", "  - fd", "  - jq", "+ tree", "+ which",
                "stop worker", "start worker", NOTICE):
        require(row in plan.splitlines(), f"missing {row} in {plan!r}")
    check("busybox cmp personal $f && echo unchanged", "unchanged")
    c.snapshot("draft")
    out = check("$s $t", None)
    require(out.splitlines()[:-2] == plan.splitlines()[:-1]
            and "Updated ~/profile.nith only" in out, f"stage disagrees with preview: {out!r}")
    check("busybox tail -n +2 $f | busybox cmp services - && echo kept", "kept")
    check("stat -c %a $f", "600")
    check("busybox cp $f staged")
    check("i=$(stat -c %i $f)")
    require("Draft unchanged." in check("$s $t", None), "stage was not idempotent")
    check('test "$i" = "$(stat -c %i $f)" && echo same', "same")
    check("busybox cmp staged $f && echo same", "same")
    check("command -v tree || echo inactive", "inactive")
    require("generation 1 verified" in check("nit verify", None) and worker(check) == pid,
            "staging activated the graph or package revision")
    c.snapshot("staged")
    print("PASS preview, one draft update, repeated no-op, same worker PID, custom service and which preserved")
    staged_export(check, "just-tree", "tree", "$t")
    require("Updated ~/profile.nith only" in check("$s $a", None), "failed to select all extras")
    staged_export(check, "all-three", "fd,jq,tree", "$a")
    require("Updated ~/profile.nith only" in check("$s $e", None), "explicit empty list failed")
    staged_export(check, "empty", "none", "$e")
    empty = check("nixith plan", None)
    require("+ which" in empty and not any("+ " + name in empty for name in ("fd", "jq", "tree")),
            f"unexpected empty preset {empty!r}")
    check("busybox tail -n +2 $f | busybox cmp services - && echo kept", "kept")
    require("Updated ~/profile.nith only" in check("$s $t", None), "tree edit failed")
    check("busybox cp $f staged")
    require(worker(check) == pid, "queued service was activated before apply")
    out = check("nixith apply", None)
    require("Package generation 2" in out and "Service generation 2" in out, f"apply failed: {out!r}")
    require(worker(check) != pid, "changed worker was not restarted by apply")
    print("PASS all extras, explicit empty list, custom service activated only by nixith apply")


def active(c, check, boot):
    require("generation 2 verified" in check("nit verify", None), "staged selection not active")
    require("tree " in check("tree --version", None), "tree is missing")
    check("command -v which >/dev/null && echo available", "available")
    check("command -v jq || echo absent", "absent")
    check("command -v fd || echo absent", "absent")
    check("busybox cmp staged profile.nith && echo same", "same")
    check("cat /run/nixith-settings/personal", "fd,jq")
    check("doas-rs check", "valid simulation: doas-rs (3 rules)")
    if boot == 1:
        c.snapshot("active")
        return
    check("nixith system save --installed again", saved("again"))
    check("busybox cmp $m again/next.nith && echo unchanged", "unchanged")
    require("Package generation 1" in check("nixith rollback", None), "rollback failed")
    require("generation 1 verified" in check("nit verify", None), "unexpected package generation after rollback")
    check("command -v tree || echo absent", "absent")
    check("busybox cmp staged profile.nith && echo retained", "retained")
    worker(check)
    c.snapshot("rollback")
    print("PASS reboot, original installer choices, unchanged access policy and rollback with draft retained")


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        for boot in (1, 2):
            with machine.guest(desktop=True) as c:
                if boot == 1:
                    c.wait("Type view, apply or Enter to keep a draft", timeout=120 if args.tcg else 60)
                    c.line("")
                    c.wait("Draft kept.")
                c.wait(PROMPT + " nixith>", timeout=120 if args.tcg else 50)

                def check(cmd, expected=""):
                    text = command(c, cmd).removesuffix(PROMPT).rstrip()
                    if expected is not None:
                        require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")
                    return text

                check("uname -r", "7.4.0")
                check("cat /proc/1/comm", "ninit")
                check("id -u", "1000")
                check("m=mine/next.nith; t=mine/tree.nith; a=mine/all.nith; e=mine/empty.nith")
                check("pkg='nixith system packages'")
                check("s='nixith system packages --stage'")
                if boot == 1:
                    first(c, check)
                active(c, check, boot)


if __name__ == "__main__":
    entry(__doc__, run)
